"""账号模式判定门禁 —— 对话模式 / 工作模式。

背景(2026-12-05): 豆包网页右上有个「对话 / 工作」开关, 豆包**按账号**把选择记在
localStorage['mode_select_value'](0=对话, 1=工作)。账号在哪个模式, 决定它走哪套
视频生成流程:
    对话模式 → 普通豆包对话通道(现有流程)
    工作模式 → 办公(飞书租户)通道, 出的是作品库原片

判据三重(见 app/engine/doubao_auth.py 的 JS_DETECT_MODE / mode_from_raw):
    ① [data-testid="conversation-mode-switch"] 里 data-active="true" 的按钮
    ② [data-testid="chat_input_action_mode"] 按钮上的文字
    ③ localStorage['mode_select_value']

这条门禁用**真页面抓到的原始信号**验证判定逻辑, 断网/没浏览器也能跑。
用法: python3 -m app.fsg.check_chat_mode
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))

# 真页面抓到的原始信号(2026-12-05, doubao.com/chat/)
RAW_CHAT = {'mode_select_value': '0', 'active_label': '对话', 'button_label': '对话',
            'has_switch': True, 'office_cookie': False, 'reply_mode': '0'}
RAW_WORK = {'mode_select_value': '1', 'active_label': '工作', 'button_label': '工作',
            'has_switch': True, 'office_cookie': True, 'reply_mode': '0'}
# 信号不全的降级场景
RAW_ONLY_LS = {'mode_select_value': '1', 'active_label': '', 'button_label': ''}
RAW_ONLY_LABEL = {'mode_select_value': None, 'active_label': '工作', 'button_label': ''}
RAW_NONE = {}


def main():
    sys.path.insert(0, ROOT)
    from app.engine.doubao_auth import MODE_CHAT, MODE_WORK, mode_from_raw

    cases = [
        ('真页面·对话模式', RAW_CHAT, MODE_CHAT),
        ('真页面·工作模式', RAW_WORK, MODE_WORK),
        ('只剩 localStorage', RAW_ONLY_LS, MODE_WORK),
        ('只剩开关文字', RAW_ONLY_LABEL, MODE_WORK),
        ('啥也没读到 → 不猜', RAW_NONE, ''),
    ]
    bad = []
    for name, raw, want in cases:
        got = mode_from_raw(raw)
        if got != want:
            bad.append('%s: 判成 %r, 应为 %r' % (name, got, want))
    # 判据优先级: 开关文字 > localStorage
    mixed = {'mode_select_value': '0', 'active_label': '工作', 'button_label': ''}
    if mode_from_raw(mixed) != MODE_WORK:
        bad.append('开关文字与 localStorage 冲突时, 应以开关为准')
    # 工作模式的作品库链接识别(原版 officeVideoLinkFromReply + validOfficeVideoDeliveryURL)
    sys.path.insert(0, ROOT)
    from app.engine.collector import find_office_video_url
    office_cases = [
        ('作品库链接', '成片已保存 https://www.doubao.com/works/99887 点这里',
         'https://www.doubao.com/works/99887'),
        ('v.doubao 短链', '原片 https://v.doubao.com/abc123', 'https://v.doubao.com/abc123'),
        ('普通对话链接不算', '看看这个 https://www.doubao.com/chat/12345', ''),
        ('空文本', '', ''),
    ]
    for name, text, want in office_cases:
        got = find_office_video_url(text)
        if got != want:
            bad.append('作品库链接识别 %s: 判成 %r, 应为 %r' % (name, got, want))
    if bad:
        print('账号模式判定有 %d 处不对:' % len(bad))
        for b in bad:
            print('  ✗', b)
        return 1
    print('账号模式判定门禁通过: 对话/工作/降级/冲突 五种情形 + 作品库链接识别 全对')
    return 0


if __name__ == '__main__':
    sys.exit(main())
