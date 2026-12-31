#!/usr/bin/env python3
# 【受保护资产 · 任何改版都不得删除或停用本文件】
# 阿飞抖音开播自动监测（秒级、10分钟以内短播不计入）：
# 北京时间 2027-01-01 00:00 起，把每场开播/关播的年月日时分秒与总时长写入 live_auto.csv，
# 供 index.html / app.html / plain.html 的「个播」栏管理员台账自动同步。
# 改版检查清单：保留本文件、保留 live_auto.csv、保留三主页面 live-chron-css 与
# liveEnabled / LIVE_AUTO_FEED / liveSyncFeed 等台账模块，以及 GitHub Actions / 每 5 分钟监测任务。
# 运行在 GitHub Actions 时设 DY_STATE_MODE=remote，状态持久化到 monitor-state 分支。
import asyncio, base64, csv, datetime as dt, json, os, subprocess, sys, time
import requests
from playwright.async_api import async_playwright

BJ = dt.timezone(dt.timedelta(hours=8))
ENABLE_AT = dt.datetime(2027, 1, 1, 0, 0, tzinfo=BJ)
MIN_DUR = 600            # 10 分钟以内（含）的短播不计入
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
TAKEOVER_SEC = 450       # 主监测心跳超过 7.5 分钟未更新，本地热备自动接管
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
    async with async_playwright() as p:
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
            if not nick:
                raise RuntimeError('empty profile')
            return st, rid, nick, 'api'
        except Exception as e:
            err = e
            log('[RETRY %d/3] credential refresh: %s' % (attempt + 1, str(e)[:120]))
            try:
                st, rid, nick = asyncio.run(fetch_via_browser())
                if nick:
                    return st, rid, nick, 'browser'
            except Exception as e2:
                err = e2
                log('[RETRY %d/3] browser refresh failed: %s' % (attempt + 1, str(e2)[:140]))
    raise RuntimeError('status fetch failed after 3 attempts: ' + str(err)[:180])


def blank_state():
    return {'live': False, 'start_epoch': 0, 'last_seen': 0, 'room_id': '', 'pending_end': None,
            'consec_err': 0, 'last_beat': 0, 'by': ''}


def _gh_headers():
    return {'Authorization': 'Bearer ' + TOKEN, 'Accept': 'application/vnd.github+json',
            'X-GitHub-Api-Version': '2022-11-28'}


def _remote_state_get():
    global _STATE_SHA
    r = requests.get(GH_API + '/contents/' + STATE_FILE,
                     params={'ref': STATE_BRANCH}, headers=_gh_headers(), timeout=15)
    if r.status_code == 404:
        _STATE_SHA = ''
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


def read_csv():
    rows = []
    if os.path.exists(CSV_PATH):
        with open(CSV_PATH, encoding='utf-8-sig', newline='') as f:
            for r in csv.reader(f):
                if len(r) >= 3 and r[0].strip() and r[0].strip() != '日期':
                    rows.append([x.strip() for x in r[:5]])
    return rows


def write_csv(rows):
    rows = sorted(rows, key=lambda r: (r[0], r[1]))
    with open(CSV_PATH, 'w', encoding='utf-8', newline='') as f:
        w = csv.writer(f, lineterminator='\n')
        w.writerow(['日期', '开始', '结束', '时长秒', '备注'])
        w.writerows(rows)


def push_csv():
    r = subprocess.run(['git', '-C', REPO, 'status', '--porcelain', '--', 'live_auto.csv'],
                       capture_output=True, text=True)
    if not r.stdout.strip():
        return False
    subprocess.run(['git', '-C', REPO, 'add', 'live_auto.csv'], check=True)
    subprocess.run(['git', '-C', REPO, 'commit', '-q', '-m', '自动监测：更新阿飞开播时长记录'], check=True)
    url = 'https://x-access-token:%s@github.com/afei-yinqu-2026/afei-yinqu-xiaoguan-2026.git' % TOKEN
    p = subprocess.run(['git', '-C', REPO, 'push', url, 'HEAD:main'], capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError('git push failed: ' + p.stderr.replace(TOKEN, '***')[:300])
    return True


def fmt_bj(epoch):
    return dt.datetime.fromtimestamp(epoch, BJ).strftime('%Y-%m-%d %H:%M:%S')


def dur_text(sec):
    h, r = divmod(int(sec), 3600)
    m, s = divmod(r, 60)
    return ('%d 小时 ' % h if h else '') + '%d 分 %d 秒' % (m, s)


def record_session(start_epoch, end_epoch, room_id):
    dur = int(end_epoch) - int(start_epoch)
    if dur < MIN_DUR:
        log('SHORT SKIP %s -> %s (%d秒 < 10分钟，不计入)' % (fmt_bj(start_epoch), fmt_bj(end_epoch), dur))
        return False
    sb = dt.datetime.fromtimestamp(start_epoch, BJ)
    eb = dt.datetime.fromtimestamp(end_epoch, BJ)
    d, a, b = sb.strftime('%Y-%m-%d'), sb.strftime('%H:%M:%S'), eb.strftime('%H:%M:%S')
    rows = read_csv()
    if not any(r[0] == d and r[1] == a and r[2] == b for r in rows):
        rows.append([d, a, b, str(dur), '自动监测'])
        write_csv(rows)
        pushed = push_csv()
        log('LIVE SAVED %s %s -> %s | %s | room=%s pushed=%s' % (d, a, b, dur_text(dur), room_id, pushed))
    else:
        log('LIVE DUPLICATE SKIPPED %s %s -> %s' % (d, a, b))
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
        if beat and 0 <= age <= TAKEOVER_SEC:
            log('YIELD 主监测心跳正常（%s，%d秒前），本地热备让位' % (s.get('by') or 'unknown', age))
            return 0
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
        if pend:
            # 上一拍疑似下播，这一拍又开播：视为短暂波动，同一场继续
            log('[RECOVER] 状态短暂波动，恢复同一场直播（原开播 %s）' % fmt_bj(int(s.get('start_epoch') or now_epoch)))
            s['pending_end'] = None
        if not s.get('live'):
            s = blank_state()
            s.update({'live': True, 'start_epoch': now_epoch, 'last_seen': now_epoch, 'room_id': rid})
            log('LIVE START %s room=%s' % (fmt_bj(now_epoch), rid))
        else:
            s['last_seen'] = now_epoch
            s['room_id'] = rid
    elif pend:
        # 连续两拍确认已下播，正式落账（避免状态抖动误判）
        record_session(int(pend['start_epoch']), int(pend['end_epoch']), pend.get('room_id') or s.get('room_id') or '')
        s = blank_state()
        log('LIVE CONFIRMED END %s' % fmt_bj(int(pend['end_epoch'])))
    elif s.get('live'):
        start_epoch = int(s.get('start_epoch') or now_epoch)
        last_seen = int(s.get('last_seen') or start_epoch)
        gap = now_epoch - last_seen
        if gap > GAP_WARN:
            log('[WARN] 监测空窗 %d 秒（>20分钟），结束时刻按保守值收尾' % gap)
            end_epoch = last_seen + 60
        else:
            end_epoch = int((last_seen + now_epoch) / 2)
        if end_epoch - start_epoch < MIN_DUR:
            log('SHORT SKIP %s -> %s (%d秒 < 10分钟，不计入)' % (fmt_bj(start_epoch), fmt_bj(end_epoch), end_epoch - start_epoch))
            s = blank_state()
        else:
            s['pending_end'] = {'start_epoch': start_epoch, 'end_epoch': end_epoch,
                                'room_id': s.get('room_id') or rid}
            log('LIVE END DETECTED %s（等待下一拍复核后写入）' % fmt_bj(end_epoch))
    else:
        log('status=0 (unchanged) via=%s' % via)
        changed = False
    if changed:
        s['last_beat'] = now_epoch
        s['by'] = RUNNER
        save_state(s)
    return 0


if __name__ == '__main__':
    sys.exit(main())
