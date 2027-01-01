#!/usr/bin/env python3
# 【受保护资产 · 云端自动续期 + 飞.json 自动备份】
# 解决两件事：
#   1) jsonstorage.com 免费空间按「最后一次写入起 30 天」过期：定时原样回写各空间，自动续期，数据零变化。
#   2) GitHub 仓里的 飞.json 不会自动更新：定时读取云端最新数据，合成并覆盖 飞.json，
#      再提交到仓库（经国内 deploy 同步后全站拿到最新兜底备份），用户完全不用手动下载上传。
# 写密钥仅来自环境变量 AFEI_VAULT_JSON（GitHub Actions secrets）或未跟踪的本地 .vault_secret.json；
# 绝不写入前端页面、公开仓库或日志。
import base64, json, os, re, socket, ssl, subprocess, sys, time
from datetime import datetime, timedelta, timezone
import requests

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = 'https://jsonstorage.com/'
GH_REPO = 'afei-yinqu-2026/afei-yinqu-xiaoguan-2026'
GH_API = 'https://api.github.com/repos/' + GH_REPO + '/contents/'
VAULT_KEYS = ['auto', 'hist', 'rbac', 'bgm', 'maint']
# (名称, 空间ID, 写Key来源) —— 来源为 vault 字段名或明文字段（后者在页面里本就公开可读）
SPACES = [
    ('主自动同步', 'Oj-mWyfG0Zwtc2', 'vault:auto'),
    ('历史备份',   'zog4D3bPKoIME8', 'vault:hist'),
    ('权限名单',   'FaCZ809nBeI2_M', 'vault:rbac'),
    ('音乐盒歌单', 'I3OIBUjttXoL27', 'vault:bgm'),
    ('留言中转',   'DgsY6UcsfvgpEK', 'sqUOhnfC_tbvzJVt1CNmcPalu6lcpcmU'),
    ('生日名册',   'bakLQEQvyTC9Y3', 'khXbLRmPc-v3tIZkDcN8fw9qVZtw9W6v'),
    ('访客小记',   'miQjUCmy6ClKAP', 'Dtu8IHIcVRejWBhxOPujDe3pVQfDEU0F'),
    ('消消乐榜',   '1a21_q_Jl0AhTb', 'BsKfV5vM3_SW-Hxcp4-d6Bv0BhpiIlaa'),
    ('跳一跳榜',   'wEHawWlRCH8YyI', 'krdC-nGG8QX23MA8H_fmbPMkDmaRkxXp'),
    ('统计活动',   'd-PzxmLvbmEIwX', 'PAzN-7vbd1rFiTdT1oAFIjt8BuS0TM3l'),
    ('旧统计云',   'lQlsZGgTcULQ52', 'Nyci8Itg-722KfA49PaTcauzeAeOcINX'),
    ('歌下短句',   '13Bm0DzC4rzZGo', 'wLGVq2gR1UcC7uUZqLi6r91X5OJFJCzO'),
]

def bj_now():
    return (datetime.now(timezone.utc) + timedelta(hours=8)).strftime('%Y-%m-%d %H:%M')

def load_vault():
    raw = os.environ.get('AFEI_VAULT_JSON', '').strip()
    if raw:
        try:
            o = json.loads(raw)
            if isinstance(o, dict) and o.get('keys'): o = o['keys']
            if isinstance(o, dict) and all(o.get(k) for k in VAULT_KEYS):
                return {k: o[k].strip() for k in VAULT_KEYS}
        except Exception:
            pass
    p = os.path.join(os.path.dirname(REPO), '.vault_secret.json')
    try:
        o = json.load(open(p, encoding='utf-8'))
        if isinstance(o, dict) and all(o.get(k) for k in VAULT_KEYS):
            return {k: o[k].strip() for k in VAULT_KEYS}
    except Exception:
        pass
    return {}

def key_for(src, vault):
    if src.startswith('vault:'):
        return vault.get(src.split(':', 1)[1], '')
    return src

SESSION = requests.Session()

def req(method, url, body=None, key=''):
    headers = {'Content-Type': 'application/json'}
    if key: headers['X-Bin-Key'] = key
    last = ''
    for attempt in range(3):
        try:
            r = SESSION.request(method, url, data=body, headers=headers, timeout=(8, 18))
            if r.ok:
                return r.content
            last = 'http-%d' % r.status_code
            if r.status_code in (400, 401, 403, 404):
                break
        except Exception as e:
            last = type(e).__name__
        time.sleep(0.7 * (attempt + 1))
    raise RuntimeError(last)

def fetch_doc(sid):
    raw = req('GET', BASE + sid)
    doc = json.loads(raw.decode('utf-8'))
    if not isinstance(doc, (dict, list)):
        raise RuntimeError('bad-doc')
    return raw, doc

def keepalive(vault):
    kept, failed = [], []
    docs = {}
    for name, sid, src in SPACES:
        key = key_for(src, vault)
        if not key:
            failed.append(name + '(无写Key)')
            continue
        try:
            raw, doc = fetch_doc(sid)
            if len(raw) < 2 or len(raw) > 100000:
                failed.append(name + '(空或超限)')
                continue
            # 原样回写：只刷新 last-write 计时，内容一字节不变
            req('PUT', BASE + sid, body=raw, key=key)
            kept.append(name)
            docs[sid] = doc
        except Exception as e:
            failed.append(name + '(' + str(e) + ')')
    return kept, failed, docs

def build_feijson(docs):
    main = docs.get('Oj-mWyfG0Zwtc2')
    if not isinstance(main, dict) or not isinstance(main.get('keys'), dict) or not main['keys']:
        raise RuntimeError('主云数据为空，拒绝覆盖 飞.json')
    path = os.path.join(REPO, '飞.json')
    try:
        old = json.load(open(path, encoding='utf-8'))
    except Exception:
        old = {}
    out = dict(old)
    out['v'] = main.get('v', 2)
    out['app'] = '音趣小馆'
    out['t'] = main.get('t') or bj_now()
    if main.get('fm'): out['fm'] = main['fm']
    if main.get('autoCloud'): out['autoCloud'] = main['autoCloud']
    out['keys'] = main['keys']
    # 备份附带统计活动 / 访客小记（访客页面会忽略这两块，只做留档）
    st = docs.get('d-PzxmLvbmEIwX')
    if isinstance(st, dict) and st:
        out['stats'] = st
    vs = docs.get('miQjUCmy6ClKAP')
    if isinstance(vs, dict) and 'days' in vs:
        out['visits'] = vs
    text = json.dumps(out, ensure_ascii=False, indent=2) + '\n'
    cur = open(path, encoding='utf-8').read() if os.path.exists(path) else ''
    if text != cur:
        open(path, 'w', encoding='utf-8').write(text)
        return True
    return False

def gh_headers():
    tok = os.environ.get('GH_TOKEN') or os.environ.get('DY_GH_TOKEN') or ''
    if not tok:
        p = os.path.join(REPO, '.dy_gh_token')
        if os.path.exists(p):
            tok = open(p, encoding='utf-8').read().strip()
    if not tok:
        raise RuntimeError('no-gh-token')
    return {'Authorization': 'Bearer ' + tok, 'Accept': 'application/vnd.github+json',
            'Content-Type': 'application/json'}

def gh_get_file(path):
    r = SESSION.get(GH_API + path, headers=gh_headers(), params={'ref': 'main'}, timeout=(8, 18))
    if not r.ok:
        return None, ''
    o = r.json()
    content = ''
    if o.get('encoding') == 'base64':
        try:
            content = base64.b64decode(o.get('content', '')).decode('utf-8', 'replace')
        except Exception:
            content = ''
    return o.get('sha', ''), content

def gh_put_file(path, text, sha, message):
    body = {'message': message, 'branch': 'main', 'content': base64.b64encode(text.encode('utf-8')).decode('ascii')}
    if sha: body['sha'] = sha
    r = SESSION.put(GH_API + path, headers=gh_headers(), data=json.dumps(body).encode('utf-8'), timeout=(8, 18))
    if not r.ok:
        raise RuntimeError('api-put-%d' % r.status_code)

def push_changes():
    """用 GitHub Contents API 覆盖提交，不依赖本机 git 凭据，Actions 与本地双活均可运行"""
    msg = '云端自动续期 + 飞.json 自动备份 ' + bj_now()
    pushed = False
    for f in ['飞.json', 'cloud-backup-state.json']:
        p = os.path.join(REPO, f)
        if not os.path.exists(p):
            continue
        text = open(p, encoding='utf-8').read()
        sha, remote = gh_get_file(f)
        if text == remote:
            continue
        gh_put_file(f, text, sha, msg)
        pushed = True
    return pushed

# 转盘多人房备用通道：平时不主动连接，只在用户点「多人同房」时按需启用；
# 每 6 小时顺带探一次连通性写入状态文件。若该通道将来失效，只需替换此地址与三页 FALLBACK_WS
# 常量（或用 ?ws= 临时覆盖），不影响主站与单机转盘。
WHEEL_WS = 'wss://ae5402123fa7be889.app.workbuddy.host/?sharecode=A7JRHGZU74'

def wheel_ws_ok():
    try:
        host = 'ae5402123fa7be889.app.workbuddy.host'
        key = base64.b64encode(os.urandom(16)).decode()
        req = ('GET /?sharecode=A7JRHGZU74 HTTP/1.1\r\n'
               'Host: ' + host + '\r\n'
               'Upgrade: websocket\r\nConnection: Upgrade\r\n'
               'Sec-WebSocket-Key: ' + key + '\r\n'
               'Sec-WebSocket-Version: 13\r\n\r\n')
        with socket.create_connection((host, 443), timeout=6) as raw:
            with ssl.create_default_context().wrap_socket(raw, server_hostname=host) as s:
                s.sendall(req.encode())
                head = s.recv(256).split(b'\r\n')[0]
                return b'101' in head
    except Exception:
        return False

def main():
    vault = load_vault()
    if not vault:
        print('[CLOUD-BACKUP] 缺少管理写密钥包 AFEI_VAULT_JSON，无法续期')
        sys.exit(2)
    kept, failed, docs = keepalive(vault)
    updated = False
    err = ''
    try:
        updated = build_feijson(docs)
    except Exception as e:
        err = str(e)
    status = 'ok' if not failed and not err else ('partial' if kept else 'fail')
    state = {
        'app': '音趣小馆-云端自动续期与备份',
        't': bj_now(),
        'cloudT': (docs.get('Oj-mWyfG0Zwtc2') or {}).get('t', ''),
        'status': status,
        'kept': kept,
        'failed': failed,
        'feijsonUpdated': updated,
        'feijsonError': err,
        'wheelWsOk': wheel_ws_ok(),
        'spanDays': 30,
    }
    open(os.path.join(REPO, 'cloud-backup-state.json'), 'w', encoding='utf-8').write(
        json.dumps(state, ensure_ascii=False, indent=2) + '\n')
    print('[CLOUD-BACKUP] %s · 续期 %d 个 · 失败 %d 个 · 飞.json更新=%s · 多人房通道=%s' % (
        state['t'], len(kept), len(failed), updated, state['wheelWsOk']))
    if failed: print('  失败明细:', ', '.join(failed))
    if err: print('  备份失败:', err)
    if '--push' in sys.argv:
        pushed = push_changes()
        print('  已推送 GitHub:', pushed)
    sys.exit(0 if status != 'fail' else 1)

if __name__ == '__main__':
    main()
