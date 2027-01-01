#!/usr/bin/env python3
# 【受保护 · 开播监测独立看门狗】
# 错峰运行在 GitHub Actions（与主监测不同的调度队列），只读心跳；
# 一旦发现主监测超过 10 分钟没有新心跳，立即通过 GitHub API 唤醒 live-monitor.yml，
# 不依赖本机或沙箱在线，也不消耗 WorkBuddy 积分。
import os, sys, time
import requests

REPO = 'afei-yinqu-2026/afei-yinqu-xiaoguan-2026'
STATE_URL = 'https://raw.githubusercontent.com/%s/monitor-state/dy_monitor_state.json' % REPO
DISPATCH_URL = 'https://api.github.com/repos/%s/actions/workflows/live-monitor.yml/dispatches' % REPO
STALE_SEC = 600  # 心跳超过 10 分钟即唤醒主监测


def main():
    token = os.environ.get('GH_TOKEN') or ''
    if not token:
        print('[WATCHDOG] 缺少 GH_TOKEN，跳过')
        return 1
    try:
        r = requests.get(STATE_URL, timeout=15, headers={'Cache-Control': 'no-cache'})
        r.raise_for_status()
        s = r.json()
    except Exception as e:
        print('[WATCHDOG] 心跳读取失败，直接唤醒主监测：' + str(e)[:120])
        s = {'last_beat': 0, 'by': ''}

    beat = int(s.get('last_beat') or 0)
    age = int(time.time()) - beat if beat else 999999
    if 0 <= age <= STALE_SEC:
        print('[WATCHDOG] HEARTBEAT_OK age=%ds by=%s，无需唤醒' % (age, s.get('by', '')))
        return 0

    try:
        w = requests.post(
            DISPATCH_URL,
            headers={'Authorization': 'Bearer ' + token,
                     'Accept': 'application/vnd.github+json',
                     'X-GitHub-Api-Version': '2022-11-28'},
            json={'ref': 'main'},
            timeout=15)
        print('[WATCHDOG] WAKEUP age=%ds by=%s -> HTTP %s' % (age, s.get('by', ''), w.status_code))
        if w.status_code >= 300:
            print('[WATCHDOG] 响应：' + w.text[:200])
            return 1
    except Exception as e:
        print('[WATCHDOG] 唤醒失败：' + str(e)[:160])
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
