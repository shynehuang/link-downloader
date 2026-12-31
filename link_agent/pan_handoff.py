"""识别网盘分享并把请求交给已打开的桌面端。"""
import re
from urllib.parse import parse_qs, urlsplit

from .desktop import app_open
from .runtime import Problem

_CANDIDATE_RE = re.compile(
    r'(?i)(?<![A-Za-z0-9.-])(?:(?:https?://)?(?:pan|yun)\.baidu\.com/|'
    r'(?:https?://)?pan\.quark\.cn/s/|(?:https?://)?drive\.uc\.cn/s/|'
    r'(?:https?://)?pan\.xunlei\.com/s/|'
    r'(?:https?://)?(?:www\.)?(?:123pan\.com|123pan\.cn|123684\.com|123865\.com|123912\.com|123592\.com)/s/|'
    r'(?:https?://)?\d+\.share\.123pan\.cn/123pan/|'
    r'(?:https?://)?(?:www\.)?mypikpak\.(?:com|net)/s/|'
    r'(?:https?://)?mega\.(?:nz|co\.nz|io)/(?:file|folder)/)'
    r'[^\s"\'<>，。；！？、（）【】《》「」]+')
_URL_TOKEN_RE = re.compile(r'''(?i)(?<![A-Za-z0-9.-])(?:https?://)?[^\s"'<>，。；！？、（）【】《》「」]+''')
_PAN_HOSTS = frozenset({
    'pan.baidu.com', 'yun.baidu.com', 'pan.quark.cn', 'drive.uc.cn', 'pan.xunlei.com',
    'www.123pan.com', '123pan.com', 'www.123pan.cn', '123pan.cn', '123684.com',
    '123865.com', '123912.com', '123592.com', 'mypikpak.com', 'www.mypikpak.com',
    'mypikpak.net', 'www.mypikpak.net', 'mega.nz', 'mega.co.nz', 'mega.io',
})
_PAN_123_SHARE_RE = re.compile(r'^\d+\.share\.123pan\.cn$', re.IGNORECASE)
_CODE_RE = re.compile(
    r'(?i)(提取码|提取碼|访问码|訪問碼|passcode|pwd|code)\s*(?:为|為|是)?\s*[:：=]?\s*'
    r'[【\[（(「『“"]?\s*([A-Za-z0-9]{4,8})\b')
_MATCHERS = (
    ('baidu', re.compile(r'(?i)^https?://(?:pan|yun)\.baidu\.com/(?:p/)?s/(1[A-Za-z0-9_-]+|[A-Za-z0-9_-]{6,})'), 'https://pan.baidu.com/s/{}'),
    ('baidu', re.compile(r'(?i)^https?://(?:pan|yun)\.baidu\.com/(?:share|wap)/init\?(?:[^#]*&)?surl=([A-Za-z0-9_-]+)'), 'https://pan.baidu.com/s/1{}'),
    ('quark', re.compile(r'(?i)^https?://pan\.quark\.cn/s/([A-Za-z0-9]+)'), 'https://pan.quark.cn/s/{}'),
    ('uc', re.compile(r'(?i)^https?://drive\.uc\.cn/s/([A-Za-z0-9_-]{6,})'), 'https://drive.uc.cn/s/{}'),
    ('xunlei', re.compile(r'(?i)^https?://pan\.xunlei\.com/s/([A-Za-z0-9_-]{6,})'), 'https://pan.xunlei.com/s/{}'),
    ('pan123', re.compile(r'(?i)^https?://(?:www\.)?(?:123pan\.com|123pan\.cn|123684\.com|123865\.com|123912\.com|123592\.com)/s/([A-Za-z0-9_-]+)'), 'https://www.123pan.com/s/{}'),
    ('pan123', re.compile(r'(?i)^https?://\d+\.share\.123pan\.cn/123pan/([A-Za-z0-9_-]+)'), 'https://www.123pan.com/s/{}'),
    ('pikpak', re.compile(r'(?i)^https?://(?:www\.)?mypikpak\.(?:com|net)/s/([A-Za-z0-9_-]+)(?:/([A-Za-z0-9_-]+))?'), 'https://mypikpak.com/s/{}'),
)
_MEGA_RE = re.compile(r'(?i)^https?://mega\.(?:nz|co\.nz|io)/(file|folder)/([A-Za-z0-9_-]{8})(?:#([A-Za-z0-9_-]+))?(?:/(file|folder)/([A-Za-z0-9_-]{8}))?')


def _code_near(text, start, end):
    after = text[end:end + 160]
    before = text[max(0, start - 160):start]
    match = _CODE_RE.search(after)
    if match is None:
        matches = list(_CODE_RE.finditer(before))
        match = matches[-1] if matches else None
    return match.group(2) if match else ''


def _pan_host_seen(text):
    for token in _URL_TOKEN_RE.findall(text):
        token = token.rstrip(".,;:!?)]}>'\"")
        if not token.lower().startswith(('http://', 'https://')):
            token = 'https://' + token
        try:
            host = urlsplit(token).hostname
        except ValueError:
            continue
        if host and (host.lower() in _PAN_HOSTS or _PAN_123_SHARE_RE.fullmatch(host)):
            return True
    return False


def _match(raw):
    raw = raw.rstrip(".,;:!?)]}>'\"")
    if not raw.lower().startswith(('http://', 'https://')):
        raw = 'https://' + raw
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return None
    query = parse_qs(parsed.query, keep_blank_values=False)
    pwd = next((query.get(k, [''])[0].strip() for k in ('pwd', 'password', 'passcode') if query.get(k)), '')
    for provider, matcher, template in _MATCHERS:
        match = matcher.match(raw)
        if match:
            link = {'provider': provider, 'id': match.group(1), 'url': template.format(match.group(1)), 'pwd': pwd}
            if provider == 'pikpak' and match.group(2):
                link['url'] += '/' + match.group(2)
                link['extra'] = {'sub': match.group(2)}
            return link
    match = _MEGA_RE.match(raw)
    if match:
        link = {'provider': 'mega', 'id': match.group(2), 'url': match.group(0), 'pwd': ''}
        link['extra'] = {'kind': match.group(1).lower(), 'key': match.group(3) or '', 'sub': match.group(5) or ''}
        return link
    return None


def detect(text):
    """返回白名单分享和是否出现了网盘域名。原始输入不会进入交接记录。"""
    text = text or ''
    links = []
    for match in _CANDIDATE_RE.finditer(text):
        link = _match(match.group(0))
        if link and not link['pwd']:
            link['pwd'] = _code_near(text, match.start(), match.end())
        if link:
            key = (link['provider'], link['id'], (link.get('extra') or {}).get('sub', ''))
            if key not in {(x['provider'], x['id'], (x.get('extra') or {}).get('sub', '')) for x in links}:
                links.append(link)
    return links, _pan_host_seen(text)


def handoff(store, text):
    links, pan_like = detect(text)
    if not pan_like:
        return None
    if not links:
        raise Problem('unsupported_pan_link', '识别到网盘网址，但不是受支持的分享链接。请提供原始分享链接。')
    if not app_open(store.runtime.desktop):
        return {'status': 'desktop_required', 'app_open': False,
                'message': '识别到网盘分享，但桌面端未打开。请先打开「链接解析下载器」后重新提交，未开始下载。'}
    request_id, fresh = store.enqueue_pan_handoff(links)
    if fresh and not app_open(store.runtime.desktop, ask=True):
        store.remove_pan_handoff(request_id)
        return {'status': 'desktop_required', 'app_open': False,
                'message': '桌面端刚刚关闭，未能交接网盘分享。请先打开软件后重新提交，未开始下载。'}
    return {'status': 'waiting_user_confirmation', 'app_open': True, 'handoff_id': request_id,
            'duplicate': not fresh,
            'message': '网盘分享已交给桌面端。请在桌面端选择文件，查看账号与临时转存空间说明，并亲自点击“确认下载”。当前尚未开始下载。'}


def receive(receiver, request):
    """调用桌面端原生网盘预览入口，不替用户确认下载。"""
    links = request.get('links') or []
    if not links:
        return False
    if not receiver.pan.alive:
        pending = getattr(receiver, '_pending_pan_handoffs', [])
        pending.append(links)
        receiver._pending_pan_handoffs = pending
        return False
    receiver._show_from_tray()
    receiver._pan_submit_links(links)
    receiver._go('parse')
    receiver.notify('已收到网盘分享。请在桌面端选择文件，查看账号与临时转存空间说明，并亲自点击“确认下载”。')
    return True
