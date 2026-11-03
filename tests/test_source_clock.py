from dataclasses import replace
from datetime import datetime,timedelta,timezone
from email.utils import format_datetime

import httpx
import pytest

from config import Settings
from domain import MarketSnapshot
from source_clock import SourceClockError,clock_reference,snapshot_business_time

NOW=datetime(2026,11,3,8,29,40,tzinfo=timezone.utc)


def headers(at,age=None):
    result={"Date":format_datetime(at,usegmt=True)}
    if age is not None:result["Age"]=str(age)
    return httpx.Headers(result)


def test_default_local_mode_never_shifts_timestamps():
    reference=clock_reference(headers(NOW+timedelta(seconds=78)),NOW,Settings())
    assert reference.offset_seconds==0 and reference.reference_at==NOW


def test_explicit_provider_mode_is_bounded_and_auditable():
    settings=replace(Settings(),clock_source="provider")
    reference=clock_reference(headers(NOW+timedelta(seconds=78)),NOW,settings,elapsed_seconds=.2)
    assert reference.offset_seconds==pytest.approx(79.2)
    source=NOW+timedelta(seconds=60)
    assert (NOW-reference.normalize(source)).total_seconds()==pytest.approx(19.2)
    assert reference.descriptor()["mode"]=="provider"
    assert reference.descriptor()["http_date"] is not None


@pytest.mark.parametrize("raw,elapsed", [({},0),({"Date":"invalid"},0),({"Date":format_datetime(NOW,usegmt=True),"Age":"-1"},0),
    ({"Date":format_datetime(NOW,usegmt=True),"Age":"nan"},0),(headers(NOW+timedelta(hours=1)),0),(headers(NOW),5)])
def test_provider_mode_missing_bad_or_excessive_clock_is_rejected(raw,elapsed):
    with pytest.raises(SourceClockError):
        clock_reference(raw,NOW,replace(Settings(),clock_source="provider"),elapsed_seconds=elapsed)


def test_cache_age_is_not_discarded_and_old_quotes_stay_old():
    reference=clock_reference(headers(NOW-timedelta(minutes=10),600),NOW,replace(Settings(),clock_source="provider"))
    quote=NOW-timedelta(minutes=10)
    assert (NOW-reference.normalize(quote)).total_seconds()>=600


def test_source_business_clock_prevents_late_signals_after_exchange_close():
    local=datetime(2026,11,3,8,59,tzinfo=timezone.utc)  # 12:29 Tehran
    reference=clock_reference(headers(local+timedelta(seconds=80)),local,replace(Settings(),clock_source="provider"))
    snapshot=MarketSnapshot(local,[],local,local,"live",reference.descriptor())
    assert Settings().in_trading_session(local)
    assert not Settings().in_trading_session(snapshot_business_time(snapshot,local))
