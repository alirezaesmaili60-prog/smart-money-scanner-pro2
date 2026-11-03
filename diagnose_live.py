"""Capture one LOCAL diagnostic cycle. No database writes, signals or Telegram."""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict,replace
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import json
import math
from pathlib import Path
import platform
import re
import subprocess
import time

import httpx

from config import Settings, TEHRAN
from domain import StockSnapshot
from enrichment import EnrichmentError, parse_closing_price_state, parse_instrument_info, parse_instrument_state
from fetcher import market_clock_diagnostics, parse_client_types, parse_market_watch
from source_clock import SourceClockError,clock_reference


def windows_clock_status(*, system=None, runner=None):
    """Read-only Windows time service status; never change/resync time from code.

    Export only numeric fields and a source category, not raw service output,
    domain/controller names, process environment or arbitrary diagnostic logs.
    """
    if (system or platform.system())!="Windows":
        return {"status":"not_windows"}
    try:
        result=(runner or subprocess.run)(["w32tm","/query","/status","/verbose"],
                    capture_output=True,text=True,timeout=5,check=False,stdin=subprocess.DEVNULL)
        if result.returncode:
            return {"status":"query_failed","exit_code":result.returncode}
        text=result.stdout
        data={"status":"query_succeeded","note":"Last service observation, not an independent live NTP measurement"}
        for label,key in (("Phase Offset","phase_offset_seconds"),("Time since Last Good Sync Time","seconds_since_last_good_sync")):
            match=re.search(r"^\s*"+re.escape(label)+r":\s*([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)s",text,re.M|re.I)
            if match:
                value=float(match.group(1))
                if math.isfinite(value):data[key]=value
        match=re.search(r"^\s*Leap Indicator:\s*(\d+)",text,re.M|re.I)
        if match:data["leap_indicator"]=int(match.group(1))
        match=re.search(r"^\s*Source:\s*(.+)$",text,re.M|re.I)
        if match:
            source=match.group(1).strip().lower()
            host=source.split(",",1)[0].strip()
            if "local cmos clock" in source or "free-running system clock" in source:
                data["source_category"]="local_clock"
            elif "vm ic time" in source:
                data["source_category"]="virtual_machine_provider"
            elif host in {"time.windows.com","time.google.com","time.cloudflare.com","pool.ntp.org"} or host.endswith(".pool.ntp.org"):
                data["source_category"]="public_time_service"
            else:data["source_category"]="other_configured_source"
        return data
    except (OSError,subprocess.SubprocessError,UnicodeError):
        return {"status":"query_unavailable"}


async def diagnose(settings, *, transport=None, clock=None):
    clock = clock or (lambda: datetime.now(timezone.utc))
    report = {"schema_version":1,"purpose":"local_public_TSETMC_response_diagnosis",
              "captured_at":clock().isoformat(),"tehran_now":clock().astimezone(TEHRAN).isoformat(),
              "system_timezone_names":list(time.tzname),"system_wall_clock":datetime.now().astimezone().isoformat(),
              "python_version":platform.python_version(),"system":platform.system(),"responses":{},
              "limits":{"max_data_age_seconds":settings.max_data_age_seconds,
                        "max_source_skew_seconds":settings.max_source_skew_seconds},
              "note":"Public market bodies and selected cache headers only; no environment dump or Telegram credentials."}
    report["clock_source"]=settings.clock_source
    references={}
    report["windows_clock_service"]=windows_clock_status()
    def check_cache_age(name):
        age=report["responses"][name].get("headers",{}).get("Age")
        if age is not None:
            try:
                value=float(age)
            except (TypeError,ValueError) as exc:
                raise EnrichmentError("Invalid HTTP cache age") from exc
            if not math.isfinite(value) or value<0 or value>min(30,settings.enrichment_cache_seconds):
                raise EnrichmentError("Official metadata response is cached too long")
    def metadata_dict(metadata):
        return {**asdict(metadata),"state_changed_at":metadata.state_changed_at.isoformat() if metadata.state_changed_at else None}
    async with httpx.AsyncClient(trust_env=False,verify=True,transport=transport,timeout=settings.timeout_seconds,
                               limits=httpx.Limits(max_connections=2,max_keepalive_connections=2),
                               headers={"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
                                        "Accept":"text/plain, */*;q=0.8","Accept-Language":"fa-IR,fa;q=0.9,en;q=0.5",
                                        "Connection":"keep-alive"}) as client:
        async def capture(name,url,headers=None):
            # A diagnostic performs one attempt per endpoint, with no retry/polling.
            at = clock()
            started=time.monotonic()
            try:
                response=await client.get(url,follow_redirects=False,headers=headers)
                at=clock()
                result={"status_code":response.status_code,"received_at":at.isoformat(),
                        "headers":{key:response.headers[key] for key in ("Date","Age","Content-Type","Retry-After") if key in response.headers},
                        "body_sha256":hashlib.sha256(response.content).hexdigest()}
                try:
                    reference=clock_reference(response.headers,at,settings,elapsed_seconds=time.monotonic()-started)
                    references[name]=reference
                    result["clock_reference"]=reference.descriptor()
                except SourceClockError as exc:
                    result["clock_reference_error"]=str(exc)
                if response.headers.get("Date"):
                    try:
                        delta=(parsedate_to_datetime(response.headers["Date"])-at).total_seconds()
                        result["http_date_minus_local_seconds"]=delta
                    except (ValueError,TypeError,OverflowError):
                        result["http_date_parse_error"]=True
                # Limit the artifact size. The normal legacy payload is far smaller.
                if len(response.content)>8*1024*1024:
                    result["error"]="Response exceeded 8 MiB diagnostic limit"
                else:
                    result["body"]=response.text
                report["responses"][name]=result
                return response.text if response.status_code==200 and "error" not in result else None,at
            except httpx.HTTPError as exc:
                report["responses"][name]={"error":type(exc).__name__,"received_at":at.isoformat()}
                return None,at
        (market_text,market_at),(clients_text,clients_at)=await asyncio.gather(
            capture("market",settings.market_url),capture("clients",settings.client_url))
        market, clients = {},{}
        for name,text,parser in (("market",market_text,parse_market_watch),("clients",clients_text,parse_client_types)):
            if text is not None:
                try:
                    parsed=parser(text)
                    if name=="market":market=parsed
                    else:clients=parsed
                except (ValueError,RuntimeError) as exc:
                    report[name+"_parse_error"]=str(exc)
        if market:
            reference=references.get("market")
            _,summary=market_clock_diagnostics(market,clients,market_at,settings,reference_at=reference.reference_at if reference else None)
            summary["source_receipt_skew_seconds"]=abs((market_at-clients_at).total_seconds())
            if settings.clock_source=="provider":
                _,local_preview=market_clock_diagnostics(market,clients,market_at,settings)
                report["market_clock_local_preview"]=local_preview
                if not reference:
                    report["market_clock_error"]="Provider clock could not be established; summary is a local-clock preview only"
                elif references.get("clients") and abs(reference.offset_seconds-references["clients"].offset_seconds)>settings.max_source_skew_seconds:
                    report["market_clock_error"]="Market/client provider clocks are inconsistent"
            report["market_clock"]=summary
        # Use the already reviewed Folad identity when available, otherwise the
        # first joined instrument. Never execute an order or signal from this data.
        code = "46348559193224090" if "46348559193224090" in market else next((c for c in market if c in clients),"46348559193224090")
        row,counts=market.get(code),clients.get(code)
        stock=StockSnapshot(code,row.symbol if row else "فولاد",row.sector_code if row else "",row.sector_code if row else "",
                            row.last_price if row else 0,row.previous_close if row else 0,row.total_volume if row else 0,
                            row.base_volume if row else 0,counts.real_buy_volume if counts else 0,
                            counts.real_buy_count if counts else 0,counts.real_sell_volume if counts else 0,
                            counts.real_sell_count if counts else 0)
        report["instrument_probe"]={"inscode":code,"symbol":stock.symbol}
        # Respect a rate-limit response across the entire one-shot diagnostic.
        throttled=any(item.get("status_code")==429 or item.get("headers",{}).get("Retry-After")
                      for item in report["responses"].values())
        if throttled:
            report["instrument_probe"]["validation_error"]="Probe skipped after a rate-limit response"
        else:
            text,received_at=await capture("instrument_info",settings.history_api_base.rstrip("/")+"/Instrument/GetInstrumentInfo/"+code,
                                          headers={"Accept":"application/json","Cache-Control":"no-cache","Pragma":"no-cache"})
            if text is not None:
                try:
                    check_cache_age("instrument_info")
                    if "instrument_info" not in references:
                        raise SourceClockError("Instrument-info reference clock unavailable")
                    info_clock=references["instrument_info"]
                    metadata=parse_instrument_info(json.loads(text),stock,info_clock.reference_at,settings.max_source_skew_seconds)
                    if metadata.state_changed_at is not None:
                        metadata=replace(metadata,state_changed_at=info_clock.normalize(metadata.state_changed_at))
                    report["instrument_probe"]["parsed"]=metadata_dict(metadata)
                    if metadata.instrument_type=="equity" and metadata.trading_status is None:
                        text,state_at=await capture("closing_price_info",settings.history_api_base.rstrip("/")+"/ClosingPrice/GetClosingPriceInfo/"+code,
                                                    headers={"Accept":"application/json","Cache-Control":"no-cache","Pragma":"no-cache"})
                        dated=False
                        if report["responses"]["closing_price_info"].get("status_code")==404:
                            day=clock().astimezone(TEHRAN).strftime("%Y%m%d")
                            text,state_at=await capture("instrument_state",settings.history_api_base.rstrip("/")+"/MarketData/GetInstrumentState/"+code+"/"+day,
                                                        headers={"Accept":"application/json","Cache-Control":"no-cache","Pragma":"no-cache"})
                            dated=True
                        if text is None:
                            report["instrument_probe"]["validation_error"]="Separate instrument-state request failed; status remains unverified"
                        else:
                            check_cache_age("instrument_state" if dated else "closing_price_info")
                            name="instrument_state" if dated else "closing_price_info"
                            if name not in references:raise SourceClockError("Instrument-state reference clock unavailable")
                            state_clock=references[name]
                            if dated:
                                status,changed=parse_instrument_state(json.loads(text),code,state_clock.reference_at,settings.max_source_skew_seconds)
                            else:
                                status,changed=parse_closing_price_state(json.loads(text),code,state_clock.reference_at,settings.max_source_skew_seconds,
                                        allow_request_bound_placeholder=True,expected_stock=stock,max_data_age_seconds=settings.max_data_age_seconds)
                            report["instrument_probe"]["parsed"].update(trading_status=status,
                                        state_changed_at=state_clock.normalize(changed).isoformat() if changed is not None else None,
                                        state_evidence="dated_event" if changed is not None else "fresh_current_quote_not_a_state_change_date")
                except (EnrichmentError,SourceClockError) as exc:
                    report["instrument_probe"]["validation_error"]=str(exc)
                except (ValueError,TypeError,KeyError):
                    report["instrument_probe"]["validation_error"]="Invalid instrument API JSON/schema"
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ack-local",action="store_true")
    parser.add_argument("--output",type=Path,default=Path("live_diagnostic.json"))
    parser.add_argument("--clock-source",choices=["local","provider"])
    args=parser.parse_args()
    if not args.ack_local:
        parser.error("Run on your own LOCAL machine only, with --ack-local")
    try:
        settings=Settings.from_env()
        if args.clock_source:settings=replace(settings,clock_source=args.clock_source)
        report=asyncio.run(diagnose(settings))
        args.output.write_text(json.dumps(report,ensure_ascii=False,allow_nan=False,indent=2),encoding="utf-8")
        print("Diagnostic saved:",args.output.resolve())
        return 0
    except Exception as exc:
        print("Diagnostic failed:",type(exc).__name__)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
