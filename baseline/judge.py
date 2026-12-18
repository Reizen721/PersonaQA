"""Pure input: observations and contract. No access to the app, case names, or model."""
def judge(events, spec):
    indexed = {e['step']: e for e in events}
    def valid(k,expected):
        if k not in indexed or indexed[k]['status'] != 200: return None
        seen=indexed[k]['fields']
        if not set(expected) <= seen.keys(): return None
        return all(seen[key]==v for key,v in expected.items())
    def combine(checks):
        if False in checks: return 'FAIL'
        return 'UNKNOWN' if None in checks else 'PASS'
    a=valid('cancel',spec['role_A_after'])
    ack=combine([a])
    final=[a,valid('claim',spec['role_B_final']),valid('after',spec['claimed'])]
    final_status=combine(final)
    def result(verdict,why):
        return dict(sender=ack,final=final_status,temporal=verdict,reason=why)
    if valid('before',spec['initial']) is not True or valid('waiting',{'候补状态':'候补中','关联活动':spec['event']}) is not True:
        return result('UNKNOWN','前置条件不成立或缺证')
    if a is None:return result('UNKNOWN','缺少取消回执')
    if not a:return result('FAIL','发起端没有显示取消成功')
    deadline=spec['deadline_inclusive']
    r=valid('reserved',spec['reserved'])
    if r is None:return result('UNKNOWN','组织者预留证据缺失')
    if not r:return result('FAIL','领取前应为空位并仅为小川预留')
    offer='poll'+str(deadline)
    delivery=valid(offer,spec['role_B_offer'])
    if delivery is None or indexed[offer]['tick']!=deadline:return result('UNKNOWN','截止时缺少有效收件证据')
    if not delivery:return result('FAIL','截止时未显示正确活动的待确认状态')
    if spec['reference_control'] not in indexed[offer]['buttons']:
        return result('FAIL','待确认页没有约定的领取按钮')
    if final_status=='UNKNOWN':return result('UNKNOWN','领取后缺少可核验的状态')
    if final_status=='FAIL':return result('FAIL','领取回执或最终名单不成立')
    return result('PASS','取消、预留、送达、领取与名单符合约定')
