import asyncio
from dataclasses import replace
from datetime import timedelta

import httpx

from enrichment import OfficialEnricher
from test_enrichment import NOW,stock,payload,settings,snapshot


def test_new_route_candidate_can_be_checked_above_legacy_price_and_below_legacy_size():
    calls=[]
    sample=replace(stock('1'),last_price=104000,base_volume=0)
    async def scenario():
        service=OfficialEnricher(settings(opportunity_engine_enabled=True),clock=lambda:NOW,
            transport=httpx.MockTransport(lambda r:(calls.append(r) or httpx.Response(200,json=payload('1')))))
        try:
            result=await service.enrich(snapshot([sample]))
            assert result.stocks[0].trading_status=='active'
        finally:await service.close()
    asyncio.run(scenario());assert len(calls)==1


def test_priority_refresh_keeps_core_candidates_and_rotates_others_without_stale_status():
    now=[NOW];calls=[]
    def response(request):
        code=request.url.path.rsplit('/',1)[-1];calls.append(code)
        return httpx.Response(200,json=payload(code))
    async def scenario():
        service=OfficialEnricher(settings(opportunity_engine_enabled=True),clock=lambda:now[0],transport=httpx.MockTransport(response))
        seen=set()
        try:
            service.prioritize(['1','2','3'])
            raw=snapshot([stock(str(n)) for n in range(1,13)])
            for _ in range(7):
                before=len(calls);result=await service.enrich(raw)
                active={s.inscode for s in result.stocks if s.trading_status=='active'}
                assert {'1','2','3'}<=active and len(active)==5
                assert len(calls)-before==5
                seen.update(active);now[0]+=timedelta(seconds=31)
            assert len(seen)==12
        finally:await service.close()
    asyncio.run(scenario())


def test_daily_classification_reused_but_current_state_refetched_and_failure_is_unknown():
    now=[NOW];calls=[];fail=[False]
    def response(request):
        calls.append(request.url.path)
        if 'GetInstrumentInfo' in request.url.path:
            value=payload();value['instrumentInfo'].pop('instrumentState')
            return httpx.Response(200,json=value)
        if fail[0]:return httpx.Response(403)
        return httpx.Response(200,json={'closingPriceInfo':{'insCode':'123',
            'instrumentState':{'cEtaval':'A','dEven':20261031,'hEven':90000}}})
    async def scenario():
        service=OfficialEnricher(settings(opportunity_engine_enabled=True),clock=lambda:now[0],transport=httpx.MockTransport(response))
        try:
            assert (await service.enrich(snapshot())).stocks[0].trading_status=='active'
            assert len(calls)==2
            now[0]+=timedelta(seconds=31)
            assert (await service.enrich(snapshot())).stocks[0].trading_status=='active'
            assert len(calls)==3 and 'GetClosingPriceInfo' in calls[-1]
            fail[0]=True;now[0]+=timedelta(seconds=31)
            value=(await service.enrich(snapshot())).stocks[0]
            assert value.instrument_type=='equity' and value.trading_status is None
            assert sum('GetInstrumentInfo' in call for call in calls)==1
            # A contradictory fresh classification cannot be overwritten by cache.
            now[0]+=timedelta(seconds=1)
            value=(await service.enrich(snapshot([replace(stock(),instrument_type='other')]))).stocks[0]
            assert value.instrument_type=='other' and value.trading_status is None
        finally:await service.close()
    asyncio.run(scenario())
