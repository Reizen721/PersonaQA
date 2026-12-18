"""第二批独立变体。沿用活动、角色、页面和原有提交处理。"""

from fixture import Workshop, row, submit


ITEMS = {
    'reopen_cancel': ('FAIL', '阿禾已取消，详情页仍能再次点击取消报名。'),
    'repeat_take': ('FAIL', '小川已领取，申请进度页仍能再次点击确认领取。'),
    'brief_other_hold': ('FAIL', '第 1 拍名单误为小林预留，第 2 拍才转给小川。'),
    'claim_transfer': ('FAIL', '领取前对应 W17，领取后小川的报名记录却关联 W27。'),
    'locked_receipts': ('PASS', '已完成的取消和领取按钮留在页面上，两者均已禁用。'),
    'batch_release': ('PASS', '前两拍名额空置且无人预留，第 2 拍同步出现预留和领取入口。'),
}


class Holdout(Workshop):
    def __init__(self, case_id):
        if case_id not in ITEMS:
            raise ValueError(case_id)
        delayed = case_id in {'brief_other_hold', 'batch_release'}
        super().__init__('deadline' if delayed else 'base')
        self.case_id = case_id

    def view(self, actor, path, method):
        code, body = super().view(actor, path, method)
        if code != 200 or not self.cancelled:
            return code, body

        case_id = self.case_id
        action = ''
        if actor == 'A' and case_id in {'reopen_cancel', 'locked_receipts'}:
            action = submit('cancel', '取消报名')
        elif actor == 'B' and self.claimed and path in {'/take', '/service'}:
            if case_id in {'repeat_take', 'locked_receipts'}:
                action = submit('take', '确认领取')
            elif case_id == 'claim_transfer':
                body = body.replace(row('关联活动', 'W17'), row('关联活动', 'W27'))
        elif actor == 'O' and not self.claimed and not self.ready():
            holder = '小林' if case_id == 'brief_other_hold' and self.tick == 1 else '无'
            body = body.replace(row('临时预留', '小川'), row('临时预留', holder))

        if action:
            if case_id == 'locked_receipts':
                action = action.replace('<button>', '<button disabled>')
            body = body.replace('<footer>', action + '<footer>')
        return code, body
