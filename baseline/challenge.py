"""独立挑战。只修改指定角色和阶段看到的内容，沿用原有提交动作。"""

from fixture import Workshop, link, row


ITEMS = {
    'cancel_reverts': ('FAIL', '小川领取后，阿禾的报名详情又显示已报名。'),
    'claim_evaporates': ('FAIL', '领取回执显示成功，刷新服务记录却退回候补中。'),
    'early_flash': ('FAIL', '小川第 1 拍短暂显示已报名，第 2 拍恢复待确认。'),
    'leftover_hold': ('FAIL', '领取后名单和人数正确，但仍为小川保留名额。'),
    'menu_copy': ('PASS', '个人中心调整消息和设置入口的文字，领取流程不变。'),
    'archive_note': ('PASS', '组织者页脚提到已归档的往期活动，不影响当前名单。'),
}


class Challenge(Workshop):
    def __init__(self, case_id):
        if case_id not in ITEMS:
            raise ValueError(case_id)
        super().__init__('base')
        self.case_id = case_id

    def ready(self):
        if self.case_id == 'early_flash':
            return self.cancelled and self.tick >= 2
        return super().ready()

    def view(self, actor, path, method):
        code, body = super().view(actor, path, method)
        if code != 200 or method != 'GET':
            return code, body

        if self.case_id == 'cancel_reverts' and actor == 'A' and self.claimed:
            body = body.replace(row('报名状态', '已取消'), row('报名状态', '已报名'))
        elif self.case_id == 'claim_evaporates' and actor == 'B' and path == '/service' and self.claimed:
            body = body.replace(row('候补状态', '已报名'), row('候补状态', '候补中'))
        elif (self.case_id == 'early_flash' and actor == 'B' and path == '/service'
              and self.cancelled and not self.claimed and self.tick == 1):
            body = body.replace(row('候补状态', '候补中'), row('候补状态', '已报名'))
        elif self.case_id == 'leftover_hold' and actor == 'O' and self.claimed:
            body = body.replace(row('临时预留', '无'), row('临时预留', '小川'))
        elif self.case_id == 'menu_copy' and actor == 'B' and path == '/home':
            body = body.replace(link('mail', '消息中心'), link('mail', '通知与提醒'))
            body = body.replace(link('profile', '个人设置'), link('profile', '账户偏好'))
        elif self.case_id == 'archive_note' and actor == 'O':
            body = body.replace('<footer>', '<footer>往期活动 W71 已归档。')
        return code, body
