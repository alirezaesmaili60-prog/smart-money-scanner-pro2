"""Explicit, bounded alignment between provider timestamps and receipt clock.

HTTP Date is not trusted UTC/NTP. In provider mode it is the provider's time
domain for measuring ages of that provider's own timestamps. Local UTC receipt
times and the complete alignment descriptor are retained for audit/replay.
"""
from dataclasses import dataclass
from datetime import datetime,timedelta,timezone
from email.utils import parsedate_to_datetime
import math


class SourceClockError(ValueError):
    pass


@dataclass(frozen=True)
class ClockReference:
    received_at: datetime
    reference_at: datetime
    mode: str
    uncertainty_seconds: float = 0
    http_date: datetime | None = None
    cache_age_seconds: float = 0

    @property
    def offset_seconds(self):
        return (self.reference_at-self.received_at).total_seconds()

    def normalize(self, source_time):
        return source_time-timedelta(seconds=self.offset_seconds)

    def descriptor(self):
        return {"mode":self.mode,"received_at":self.received_at.isoformat(),
                "reference_at":self.reference_at.isoformat(),"offset_seconds":self.offset_seconds,
                "uncertainty_seconds":self.uncertainty_seconds,
                "http_date":self.http_date.isoformat() if self.http_date else None,
                "cache_age_seconds":self.cache_age_seconds}


def clock_reference(headers,received_at,settings,*,elapsed_seconds=0):
    if received_at.tzinfo is None or received_at.utcoffset() is None:
        raise SourceClockError("Receipt time must include a timezone")
    received_at=received_at.astimezone(timezone.utc)
    mode=getattr(settings,"clock_source","local")
    if mode=="local":
        return ClockReference(received_at,received_at,"local")
    if mode!="provider":
        raise SourceClockError("Unknown source clock mode")
    if not math.isfinite(elapsed_seconds) or not 0<=elapsed_seconds<=4:
        raise SourceClockError("Response too slow for provider-clock alignment (maximum 4 seconds)")
    try:
        raw_date=headers.get("Date")
        if not raw_date:raise ValueError
        at=parsedate_to_datetime(raw_date)
        if at.tzinfo is None:raise ValueError
        at=at.astimezone(timezone.utc)
        age=float(headers.get("Age","0"))
        if not math.isfinite(age) or age<0:raise ValueError
    except (ValueError,TypeError,OverflowError) as exc:
        raise SourceClockError("Provider clock needs valid HTTP Date and nonnegative Age") from exc
    # One second covers HTTP Date quantization; full RTT is a conservative upper
    # bound on response transit. Older cache entries remain older, never reset.
    uncertainty=1+elapsed_seconds
    reference=at+timedelta(seconds=age+uncertainty)
    limit=getattr(settings,"max_clock_offset_seconds",120)
    if abs((reference-received_at).total_seconds())>limit:
        raise SourceClockError(f"Provider/local clock difference exceeds {limit:g} seconds")
    return ClockReference(received_at,reference,"provider",uncertainty,at,age)


def snapshot_business_time(snapshot,now):
    """Provider time advances with local elapsed time; never changes OS time."""
    info=getattr(snapshot,"clock_info",None)
    if not info or info.get("mode")!="provider":
        return now
    reference=datetime.fromisoformat(info["reference_at"])
    received=datetime.fromisoformat(info["received_at"])
    if any(x.tzinfo is None or x.utcoffset() is None for x in (reference,received,now)):
        raise SourceClockError("Business clock timestamps must include timezones")
    if abs((reference-received).total_seconds())>300:
        raise SourceClockError("Recorded provider clock difference exceeds 300 seconds")
    return reference+(now-received)
