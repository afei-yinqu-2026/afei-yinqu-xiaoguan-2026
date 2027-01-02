#!/usr/bin/env python3
# 【受保护资产 · 任何改版都不得删除或停用本文件】
# 阿飞抖音开播自动监测（秒级、10分钟以内短播不计入）：
# 开播起点以直播间公开接口 start_time 为准（fetch_room_start 校准 + 落账前终校），
# 绝不把「监测恢复后第一次检测到已播的时刻」误当成开播时刻。
# 北京时间 2027-01-01 00:00 起，把每场开播/关播的年月日时分秒与总时长写入 live_auto.csv，
# 供 index.html / app.html / plain.html 的「个播」栏管理员台账自动同步。
# 改版检查清单：保留本文件、保留 live_auto.csv、保留三主页面 live-chron-css 与
# liveEnabled / LIVE_AUTO_FEED / liveSyncFeed 等台账模块，以及 GitHub Actions / 每 5 分钟监测任务。
# 运行在 GitHub Actions 时设 DY_STATE_MODE=remote，状态持久化到 monitor-state 分支。
import asyncio, base64, csv, datetime as dt, io, json, os, subprocess, sys, time
import requests
from urllib.parse import quote
from playwright.async_api import async_playwright

BJ = dt.timezone(dt.timedelta(hours=8))
ENABLE_AT = dt.datetime(2027, 1, 1, 0, 0, tzinfo=BJ)
MIN_DUR = 600            # 10 分钟以内（含 10 分钟）的短播不计入
GAP_WARN = 1200          # 连续监测空窗超过 20 分钟视为中断
SEC_UID = 'MS4wLjABAAAAdAnDNT8BJkREEY8uNGXJx2TX1_-W3dMxkiZ9p5znmb8'
PAGE = 'https://www.douyin.com/user/' + SEC_UID
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSV_PATH = REPO + '/live_auto.csv'
STATE_PATH = REPO + '/dy_monitor_state.json'
CRED_PATH = '/tmp/dy_api_cred.json'
LOG = '/tmp/dy_monitor.log'
STATE_MODE = os.environ.get('DY_STATE_MODE', 'local')
GH_API = 'https://api.github.com/repos/afei-yinqu-2026/afei-yinqu-xiaoguan-2026'
STATE_BRANCH = 'monitor-state'
STATE_FILE = 'dy_monitor_state.json'
RUNNER = os.environ.get('DY_RUNNER', 'local')
TAKEOVER_SEC = 180       # 主监测心跳超过 3 分钟未更新，本地热备立即自动接管（缩短空窗）
_STATE_SHA = ''
# 令牌只从本机环境变量或未跟踪文件读取，绝不写进仓库
TOKEN = os.environ.get('DY_GH_TOKEN') or ''
if not TOKEN:
    try:
        TOKEN = open(REPO + '/.dy_gh_token', encoding='utf-8').read().strip()
    except Exception:
        TOKEN = ''
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36'


def log(msg):
    line = dt.datetime.now(BJ).strftime('%Y-%m-%d %H:%M:%S') + ' ' + msg
    print(line, flush=True)
    try:
        with open(LOG, 'a', encoding='utf-8') as f:
            f.write(line + '\n')
    except Exception:
        pass


def parse_live(obj):
    u = (obj or {}).get('user') or {}
    st = u.get('live_status')
    rid = u.get('room_id') or u.get('room_id_str') or 0
    try:
        st = int(st or 0)
    except Exception:
        st = 0
    return st, str(rid), u.get('nickname', '')


async def fetch_via_browser():
    # 本机热备复用已扫码登录的 Chrome 配置，降低抖音风控拦截概率；
    # GitHub Actions 无该目录时自动退回无痕浏览器。
    prof = os.path.abspath(REPO + '/../xd_profile')
    has_prof = os.path.isdir(prof)
    async with async_playwright() as p:
        if has_prof:
            c = await p.chromium.launch_persistent_context(
                prof, headless=True, user_agent=UA, viewport={'width': 1280, 'height': 900},
                args=['--disable-blink-features=AutomationControlled'])
            pg = c.pages[0] if c.pages else await c.new_page()
            b = None
        else:
            b = await p.chromium.launch()
            c = await b.new_context(user_agent=UA, viewport={'width': 1280, 'height': 900})
            pg = await c.new_page()
        cap = {}

        async def on_req(r):
            if 'user/profile/other' in r.url:
                cap['url'] = r.url
                cap['headers'] = await r.all_headers()

        pg.on('request', lambda r: asyncio.create_task(on_req(r)))
        await pg.goto(PAGE, wait_until='domcontentloaded', timeout=30000)
        await pg.wait_for_timeout(3200)
        cookies = await c.cookies()
        await c.close()
        if b is not None:
            await b.close()
    if not cap.get('url'):
        raise RuntimeError('profile API not captured')
    h = {k: v for k, v in cap['headers'].items()
         if not k.startswith(':') and k.lower() not in ('host', 'content-length', 'accept-encoding', 'connection', 'cookie')}
    json.dump({'url': cap['url'], 'headers': h, 'cookies': cookies}, open(CRED_PATH, 'w'), ensure_ascii=False)
    r = requests.get(cap['url'], headers=h, cookies={x['name']: x['value'] for x in cookies}, timeout=15)
    r.raise_for_status()
    return parse_live(r.json())


def fetch_status():
    err = None
    for attempt in range(3):
        try:
            cred = json.load(open(CRED_PATH, encoding='utf-8'))
            h = cred['headers']
            ck = {x['name']: x['value'] for x in cred['cookies']}
            r = requests.get(cred['url'], headers=h, cookies=ck, timeout=12)
            r.raise_for_status()
            st, rid, nick = parse_live(r.json())
            if '阿飞' not in (nick or ''):
                raise RuntimeError('账号不匹配，拒绝记录：' + str(nick)[:60])
            return st, rid, nick, 'api'
        except Exception as e:
            err = e
            log('[RETRY %d/3] credential refresh: %s' % (attempt + 1, str(e)[:120]))
            try:
                st, rid, nick = asyncio.run(fetch_via_browser())
                if '阿飞' in (nick or ''):
                    return st, rid, nick, 'browser'
            except Exception as e2:
                err = e2
                log('[RETRY %d/3] browser refresh failed: %s' % (attempt + 1, str(e2)[:140]))
    raise RuntimeError('status fetch failed after 3 attempts: ' + str(err)[:180])


def fetch_room_start(rid):
    """直播间公开信息接口返回真实开播时间戳（start_time / create_time）；失败返回 0。
    用于在监测断档后校准起点，避免把「第一次检测到已播」误当成开播时刻。"""
    if not rid:
        return 0
    try:
        u = ('https://webcast.amemv.com/webcast/room/reflow/info/'
             '?room_id=%s&app_id=1128&live_id=1' % rid)
        r = requests.get(u, headers={'User-Agent': UA}, timeout=8)
        r.raise_for_status()
        room = ((r.json().get('data') or {}).get('room') or {})
        for k in ('start_time', 'create_time'):
            v = room.get(k)
            if v and str(v).isdigit():
                t = int(v)
                if t > 1700000000:
                    return t
    except Exception as e:
        log('[WARN] 精确开播时间读取失败（不影响本轮状态）：' + str(e)[:100])
    return 0


def fetch_room_times(rid):
    """直播间公开接口返回真实开播/关播时间戳；失败返回 (0, 0)。
    下播(status=4)后 finish_time 为服务端记录的精确关播时刻，优先于两拍中点估算。"""
    if not rid:
        return 0, 0
    try:
        u = ('https://webcast.amemv.com/webcast/room/reflow/info/'
             '?room_id=%s&app_id=1128&live_id=1' % rid)
        r = requests.get(u, headers={'User-Agent': UA}, timeout=8)
        r.raise_for_status()
        room = ((r.json().get('data') or {}).get('room') or {})
        st = 0
        for k in ('start_time', 'create_time'):
            v = room.get(k)
            if v and str(v).isdigit() and int(v) > 1700000000:
                st = int(v)
                break
        en = 0
        v = room.get('finish_time') or room.get('stream_close_time')
        if v and str(v).isdigit() and int(v) > 1700000000:
            en = int(v)
        now_epoch = int(time.time())
        if st and st > now_epoch + 60:
            st = 0
        if en and (en > now_epoch + 60 or (st and en < st)):
            en = 0
        return st, en
    except Exception as e:
        log('[WARN] 精确开/关播时间读取失败（不影响本轮状态）：' + str(e)[:100])
    return 0, 0


def sync_cn_csv():
    """GitHub 主仓权威台账、云端续期状态与飞.json 备份一有更新，立即同步发布到国内固定入口，
    保证站内刷新即见新场次与最新备份状态，不依赖人工发布。"""
    deploy = os.path.abspath(REPO + '/../deploy')
    pub = '/root/.codebuddy/skills/sites/scripts/publish.js'
    if not os.path.isdir(deploy) or not os.path.isfile(pub):
        return False
    base = 'https://raw.githubusercontent.com/afei-yinqu-2026/afei-yinqu-xiaoguan-2026/main/'
    targets = [
        ('live_auto.csv', lambda x: x.startswith('日期,开始')),
        ('cloud-backup-state.json', lambda x: '"status"' in x and '"t"' in x),
        ('飞.json', lambda x: x.lstrip().startswith('{')),
    ]
    changed = []
    try:
        for name, valid in targets:
            raw = requests.get(base + quote(name), headers={'Cache-Control': 'no-cache'}, timeout=20).text
            if not valid(raw):
                continue
            dst = deploy + '/' + name
            old = ''
            if os.path.isfile(dst):
                old = open(dst, encoding='utf-8').read()
            if raw == old:
                continue
            with open(dst, 'w', encoding='utf-8', newline='') as f:
                f.write(raw)
            changed.append(name)
        if not changed:
            return False
        r = subprocess.run(['node', pub, '--dir', deploy, '--language', 'static'],
                           capture_output=True, text=True, timeout=90)
        if r.returncode == 0 and '"verified":true' in r.stdout:
            log('CN 同步已发布到国内入口: ' + ', '.join(changed))
            return True
        log('[WARN] CN 发布失败：' + (r.stderr or r.stdout)[:140])
    except Exception as e:
        log('[WARN] CN 同步失败：' + str(e)[:140])
    return False


def blank_state():
    return {'live': False, 'start_epoch': 0, 'last_seen': 0, 'room_id': '', 'pending_end': None,
            'consec_err': 0, 'last_beat': 0, 'by': ''}


def _gh_headers():
    return {'Authorization': 'Bearer ' + TOKEN, 'Accept': 'application/vnd.github+json',
            'X-GitHub-Api-Version': '2022-11-28'}


def _ensure_state_branch():
    r = requests.get(GH_API + '/git/ref/heads/' + STATE_BRANCH, headers=_gh_headers(), timeout=15)
    if r.status_code == 200:
        return
    m = requests.get(GH_API + '/git/ref/heads/main', headers=_gh_headers(), timeout=15)
    m.raise_for_status()
    c = requests.post(GH_API + '/git/refs', headers=_gh_headers(),
                      json={'ref': 'refs/heads/' + STATE_BRANCH, 'sha': m.json()['object']['sha']}, timeout=15)
    if c.status_code not in (201, 422):
        c.raise_for_status()


def _remote_state_get():
    global _STATE_SHA
    r = requests.get(GH_API + '/contents/' + STATE_FILE,
                     params={'ref': STATE_BRANCH}, headers=_gh_headers(), timeout=15)
    if r.status_code == 401:
        log('[ALERT] GitHub 令牌已失效，请更新 repo/.dy_gh_token')
    if r.status_code == 404:
        _STATE_SHA = ''
        _ensure_state_branch()
        return blank_state()
    r.raise_for_status()
    d = r.json()
    _STATE_SHA = d.get('sha', '')
    try:
        raw = base64.b64decode(d.get('content', '')).decode('utf-8')
        s = json.loads(raw)
        return s if isinstance(s, dict) else blank_state()
    except Exception:
        return blank_state()


def load_state():
    if STATE_MODE == 'remote':
        try:
            base = blank_state()
            base.update(_remote_state_get())
            return base
        except Exception as e:
            raise RuntimeError('remote state read failed: ' + str(e)[:140])
    try:
        s = json.load(open(STATE_PATH, encoding='utf-8'))
        if not isinstance(s, dict):
            return blank_state()
        base = blank_state()
        base.update(s)
        return base
    except Exception:
        return blank_state()


def save_state(s):
    if STATE_MODE == 'remote':
        global _STATE_SHA
        payload = {'message': '开播监测状态更新', 'branch': STATE_BRANCH,
                   'content': base64.b64encode(json.dumps(s, ensure_ascii=False).encode('utf-8')).decode('ascii')}
        if _STATE_SHA:
            payload['sha'] = _STATE_SHA
        r = requests.put(GH_API + '/contents/' + STATE_FILE, headers=_gh_headers(), json=payload, timeout=15)
        if r.status_code == 409:
            # 并发冲突：重读最新 sha 后再试一次
            _remote_state_get()
            payload['sha'] = _STATE_SHA
            r = requests.put(GH_API + '/contents/' + STATE_FILE, headers=_gh_headers(), json=payload, timeout=15)
        r.raise_for_status()
        _STATE_SHA = (r.json() or {}).get('content', {}).get('sha', _STATE_SHA)
        return
    json.dump(s, open(STATE_PATH, 'w'), ensure_ascii=False, indent=1)


def _parse_csv_text(text):
    rows = []
    for r in csv.reader(io.StringIO(text or '')):
        if len(r) >= 3 and r[0].strip() and r[0].strip() != '日期':
            rows.append([x.strip() for x in r[:5]])
    return rows


def _csv_text(rows):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator='\n')
    w.writerow(['日期', '开始', '结束', '时长秒', '备注'])
    w.writerows(sorted(rows, key=lambda r: (r[0], r[1])))
    return buf.getvalue()


def read_csv():
    try:
        with open(CSV_PATH, encoding='utf-8-sig', newline='') as f:
            return _parse_csv_text(f.read())
    except Exception:
        return []


def write_csv(rows):
    with open(CSV_PATH, 'w', encoding='utf-8', newline='') as f:
        f.write(_csv_text(rows))


def _remote_csv_get():
    r = requests.get(GH_API + '/contents/live_auto.csv',
                     params={'ref': 'main'}, headers=_gh_headers(), timeout=15)
    if r.status_code == 401:
        log('[ALERT] GitHub 令牌已失效，请更新 repo/.dy_gh_token')
    if r.status_code == 404:
        return [], ''
    r.raise_for_status()
    d = r.json()
    return _parse_csv_text(base64.b64decode(d.get('content', '')).decode('utf-8-sig')), d.get('sha', '')


def push_csv():
    """远端合并写入，不依赖本地 git 工作区；并发冲突自动重试，保证任何一场都不丢。"""
    local = read_csv()
    if not local:
        return False
    for attempt in range(3):
        try:
            remote, sha = _remote_csv_get()
            merged = list(remote)
            for row in local:
                if not any(r[:3] == row[:3] for r in merged):
                    merged.append(row)
            payload = {'message': '自动监测：更新阿飞开播时长记录', 'branch': 'main',
                       'content': base64.b64encode(_csv_text(merged).encode('utf-8')).decode('ascii')}
            if sha:
                payload['sha'] = sha
            r = requests.put(GH_API + '/contents/live_auto.csv', headers=_gh_headers(), json=payload, timeout=15)
            if r.status_code == 409:
                continue
            if r.status_code == 401:
                log('[ALERT] GitHub 令牌已失效，请更新 repo/.dy_gh_token')
            r.raise_for_status()
            write_csv(merged)
            mirror_csv(_csv_text(merged))
            return len(merged) > len(remote)
        except Exception as e:
            if attempt == 2:
                raise RuntimeError('CSV 远端合并失败：' + str(e)[:180])
    return False


def mirror_csv(text):
    """主台账双副本：同步镜像 + 当日快照到 monitor-state 分支，main 被误改也能完整恢复。"""
    if not TOKEN:
        return False
    day = dt.datetime.now(BJ).strftime('%Y-%m-%d')
    ok = True
    for path, label in [('live_auto.csv', '台账镜像'), ('archive/live_auto_%s.csv' % day, '当日快照')]:
        for attempt in range(2):
            try:
                r = requests.get(GH_API + '/contents/' + path,
                                 params={'ref': STATE_BRANCH}, headers=_gh_headers(), timeout=15)
                sha = r.json().get('sha', '') if r.status_code == 200 else ''
                if r.status_code not in (200, 404):
                    r.raise_for_status()
                payload = {'message': '自动监测：' + label, 'branch': STATE_BRANCH,
                           'content': base64.b64encode(text.encode('utf-8')).decode('ascii')}
                if sha:
                    payload['sha'] = sha
                w = requests.put(GH_API + '/contents/' + path, headers=_gh_headers(), json=payload, timeout=15)
                if w.status_code == 409:
                    continue
                w.raise_for_status()
                break
            except Exception as e:
                if attempt == 1:
                    log('[WARN] %s写入失败：%s' % (label, str(e)[:140]))
                    ok = False
    return ok


def fmt_bj(epoch):
    return dt.datetime.fromtimestamp(epoch, BJ).strftime('%Y-%m-%d %H:%M:%S')


def dur_text(sec):
    h, r = divmod(int(sec), 3600)
    m, s = divmod(r, 60)
    return ('%d 小时 ' % h if h else '') + '%d 分 %d 秒' % (m, s)


def record_session(start_epoch, end_epoch, room_id):
    dur = int(end_epoch) - int(start_epoch)
    if dur <= MIN_DUR:
        log('SHORT SKIP %s -> %s (%d秒 ≤ 10分钟，不计入)' % (fmt_bj(start_epoch), fmt_bj(end_epoch), dur))
        return False
    sb = dt.datetime.fromtimestamp(start_epoch, BJ)
    eb = dt.datetime.fromtimestamp(end_epoch, BJ)
    d, a, b = sb.strftime('%Y-%m-%d'), sb.strftime('%H:%M:%S'), eb.strftime('%H:%M:%S')
    rows = read_csv()
    if not any(r[0] == d and r[1] == a and r[2] == b for r in rows):
        rows.append([d, a, b, str(dur), '自动监测'])
        write_csv(rows)
    pushed = push_csv()
    if pushed:
        log('LIVE SAVED %s %s -> %s | %s | room=%s' % (d, a, b, dur_text(dur), room_id))
    else:
        log('LIVE SYNCED %s %s -> %s（远端已存在，去重不重复）' % (d, a, b))
    return True


def main():
    now = dt.datetime.now(BJ)
    if STATE_MODE == 'remote' and not TOKEN:
        log('[ALERT] remote 模式缺少 DY_GH_TOKEN')
        return 1
    try:
        s = load_state()
    except Exception as e:
        log('[ALERT] 状态读取失败，跳过本轮以免误记：' + str(e)[:160])
        return 1
    # 双活热备：GitHub Actions 为主监测；本地任务发现主监测心跳新鲜时静默让位，
    # 主监测一旦停摆超过 TAKEOVER_SEC，本地立即自动接管，无需人工介入。
    if STATE_MODE == 'remote' and RUNNER != 'actions':
        beat = int(s.get('last_beat') or 0)
        age = int(time.time()) - beat
        # 只有 GitHub Actions 真正写入的新鲜心跳才让位；若心跳是本地自己写的，
        # 说明云端主跑尚未接手，本地必须每 5 分钟连续检测，不能隔拍空转。
        if beat and s.get('by') == 'actions' and 0 <= age <= TAKEOVER_SEC:
            log('YIELD 主监测心跳正常（actions，%d秒前），本地热备让位' % age)
            return 0
        if beat and s.get('by') == 'local' and 0 <= age <= TAKEOVER_SEC:
            log('KEEP 本地热备连续接管（上一拍 %d秒前），保持每5分钟检测' % age)
        else:
            log('TAKEOVER 主监测心跳已过期（%d秒），本地热备接管' % (age if beat else -1))
    try:
        st, rid, nick, via = fetch_status()
    except Exception as e:
        log('[ALERT] 检测失败：' + str(e)[:180])
        s['consec_err'] = int(s.get('consec_err') or 0) + 1
        if s['consec_err'] >= 2:
            log('[ALERT] 已连续 %d 次检测失败，请检查抖音风控/凭据与网络' % s['consec_err'])
        try:
            save_state(s)
        except Exception as e2:
            log('[ALERT] 失败状态写回失败：' + str(e2)[:140])
        return 1
    live = st > 0
    now_epoch = int(time.time())
    s['last_beat'] = now_epoch
    s['by'] = RUNNER
    if now < ENABLE_AT:
        if STATE_MODE == 'remote':
            # 仅更新 monitor-state 分支的心跳时间戳，不写 live_auto.csv、不统计任何场次
            try:
                save_state(s)
            except Exception as e:
                log('[WARN] 心跳写回失败：' + str(e)[:140])
        log('PRE-2027 status=%s room=%s nick=%s via=%s (仅测试，不写入任何记录)' % (st, rid, nick, via))
        return 0

    s['consec_err'] = 0
    changed = True
    pend = s.get('pending_end')

    if live:
        real_start = fetch_room_start(rid)
        if real_start > now_epoch + 60:
            real_start = 0
        if pend:
            # 上一拍疑似下播，这一拍又开播：视为短暂波动，同一场继续
            log('[RECOVER] 状态短暂波动，恢复同一场直播（原开播 %s）' % fmt_bj(int(s.get('start_epoch') or now_epoch)))
            s['pending_end'] = None
        if not s.get('live'):
            s = blank_state()
            start_epoch = real_start or now_epoch
            s.update({'live': True, 'start_epoch': start_epoch, 'last_seen': now_epoch, 'room_id': rid})
            log('LIVE START %s room=%s%s' % (
                fmt_bj(start_epoch), rid,
                (' (精确开播时间，首次检测延迟 %d秒)' % (now_epoch - start_epoch)) if real_start else ''))
        else:
            s['last_seen'] = now_epoch
            s['room_id'] = rid
            old_start = int(s.get('start_epoch') or 0)
            if real_start and abs(real_start - old_start) > 60:
                log('[CALIB] 开播起点校准 %s -> %s（直播间真实开播时间）' % (
                    fmt_bj(old_start) if old_start else '空', fmt_bj(real_start)))
                s['start_epoch'] = real_start
    elif pend or s.get('live'):
        # 检测到下播：当拍立即二次复核 + 用直播间真实 start_time / finish_time 校准，随即落账，
        # 不再等下一拍（旧版残留的 pending_end 也在本拍一并结清）。
        start_epoch = int(pend['start_epoch']) if pend else int(s.get('start_epoch') or now_epoch)
        last_seen = int(s.get('last_seen') or start_epoch)
        room_id = (pend.get('room_id') if pend else s.get('room_id')) or rid
        fallback_end = int(pend['end_epoch']) if pend else None
        if not fallback_end:
            gap = now_epoch - last_seen
            if gap > GAP_WARN:
                log('[WARN] 监测空窗 %d 秒（>20分钟），结束时刻按保守值收尾' % gap)
                fallback_end = last_seen + 60
            else:
                fallback_end = int((last_seen + now_epoch) / 2)
        # 当拍二次确认：几秒内再查一次，防止状态抖动误判下播
        confirmed = True
        try:
            st2, rid2, nick2, via2 = fetch_status()
            if st2 > 0 and '阿飞' in (nick2 or ''):
                confirmed = False
        except Exception as e:
            log('[WARN] 下播复核请求失败，按本拍检测收尾：' + str(e)[:100])
        if not confirmed:
            s = blank_state()
            s.update({'live': True, 'start_epoch': start_epoch,
                      'last_seen': int(time.time()), 'room_id': rid2 or room_id})
            log('[RECOVER] 下播复核时仍在播，恢复同一场直播（原开播 %s）' % fmt_bj(start_epoch))
        else:
            real_start, real_end = fetch_room_times(room_id)
            # 观测窗口交叉校验：服务端时间戳必须落在「最后一次看到在播」与「本拍首次看到已下播」
            # 之间（容差 60 秒）；异常值一律不采信，防止接口延迟/取整把时间记偏几分钟。
            off_now = int(time.time())
            start_ok = bool(real_start and real_start <= max(last_seen, start_epoch) + 60
                            and real_start >= start_epoch - 3600)
            end_ok = bool(real_end and real_end >= last_seen - 60 and real_end <= off_now + 60
                          and real_end > (real_start if start_ok else start_epoch))
            if start_ok and end_ok:
                log('[CALIB] 直播间真实起止 %s -> %s（观测窗口校验通过，当拍落账）' % (
                    fmt_bj(real_start), fmt_bj(real_end)))
                start_epoch, end_epoch = real_start, real_end
            else:
                if real_end and not end_ok:
                    log('[WARN] 关播时间 %s 不在观测窗口 %s ~ %s 内，不采信，改用观测值' % (
                        fmt_bj(real_end), fmt_bj(last_seen), fmt_bj(off_now)))
                if start_ok and abs(real_start - start_epoch) > 60 and real_start < fallback_end:
                    log('[CALIB-FINAL] 落账前起点校准 %s -> %s（直播间真实开播时间）' % (
                        fmt_bj(start_epoch), fmt_bj(real_start)))
                    start_epoch = real_start
                end_epoch = fallback_end
            record_session(start_epoch, end_epoch, room_id)
            s = blank_state()
            log('LIVE CONFIRMED END %s（当拍已登记）' % fmt_bj(end_epoch))
    else:
        log('status=0 (unchanged) via=%s' % via)
        changed = False
    # 即使直播状态无变化，remote 模式也必须续写心跳：
    # 双活靠 last_beat/by 判断对方是否存活，否则没开播时热备接管了也看不出在线。
    if changed or STATE_MODE == 'remote':
        s['last_beat'] = now_epoch
        s['by'] = RUNNER
        save_state(s)
    return 0


if __name__ == '__main__':
    rc = main()
    try:
        sync_cn_csv()
    except Exception as e:
        log('[WARN] 国内入口同步异常：' + str(e)[:120])
    sys.exit(rc)
