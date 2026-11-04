"""Supplementary diagnostics, not identification of counterparties or fitted probabilities."""
from dataclasses import dataclass
import math

VERSION = 'supplementary-v1'


@dataclass(frozen=True)
class Assessment:
    average_volume_30d: float | None = None
    volume_ratio_30d: float | None = None
    history_sessions: int = 0
    history_last_session: str | None = None
    history_status: str = 'unavailable'
    transfer_risk: str = 'unknown'
    transfer_reason: str = 'insufficient_data;counterparties_unavailable'
    signal_confirmation: str = 'unavailable'
    assessment_version: str = VERSION


def assess(stock, *, valid=True):
    avg=stock.average_volume_30d
    sessions=stock.history_sessions
    history_ok=(stock.history_status=='ready' and sessions==30 and avg is not None
                and isinstance(avg,(int,float)) and not isinstance(avg,bool) and math.isfinite(avg) and avg>0)
    ratio=stock.total_volume/avg if history_ok and valid else None
    result=dict(average_volume_30d=avg if history_ok else None, volume_ratio_30d=ratio,
                history_sessions=sessions, history_last_session=stock.history_last_session,
                history_status=stock.history_status if history_ok else ('invalid' if stock.history_status=='ready' else stock.history_status))
    values=(stock.total_volume,stock.real_buy_volume,stock.real_sell_volume,stock.last_price,stock.previous_close)
    if not valid or not all(isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) and v>0 for v in values):
        return Assessment(**result)
    if (stock.real_buy_count<=0 or stock.real_sell_count<=0
            or max(stock.real_buy_volume,stock.real_sell_volume)>stock.total_volume):
        return Assessment(**result)
    # Institutional sell volume is inferred, not an observed counterparty match.
    institutional_sell=stock.total_volume-stock.real_sell_volume
    real_net=stock.real_buy_volume-stock.real_sell_volume
    institutional_supply=institutional_sell/stock.total_volume>=.8 and real_net>0
    concentrated=stock.real_buy_count<=3
    flat=abs((stock.last_price/stock.previous_close-1)*100)<=.5
    unusual=ratio is not None and ratio>=1.8
    flags=[]
    if institutional_supply:flags.append('institutional_supply_ge_80pct_with_real_net_buy')
    if concentrated:flags.append('real_buyers_le_3')
    if flat:flags.append('price_change_abs_le_0_5pct')
    if unusual:flags.append('volume_ge_1_8x_30_sessions')
    # Aggregate data cannot rule out transfers, including transfers within real accounts.
    if institutional_supply and concentrated and flat and unusual:risk='high'
    elif institutional_supply and (concentrated or (flat and unusual)):risk='caution'
    else:risk='not_flagged'
    confirmation=('caution' if risk in {'high','caution'} else
                  'unavailable' if ratio is None else 'supported' if unusual else 'weak_volume')
    return Assessment(**result,transfer_risk=risk,
                      transfer_reason=';'.join(flags+['aggregate_heuristic_not_proof','counterparties_unavailable']),
                      signal_confirmation=confirmation)
