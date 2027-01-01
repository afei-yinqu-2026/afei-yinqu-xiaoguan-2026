#!/usr/bin/env python3
# 【受保护资产 · 发版防呆工具】
# 用法：
#   python3.11 tools/release.py check                 校验版本一致性与受保护资产
#   python3.11 tools/release.py bump "2027-01-01 12:00" 一键同步全站版本
# 配合 .git/hooks/pre-push：改了页面或 sw.js 却没升版本号时直接拒绝推送；
# 配合 .github/workflows/protect.yml：任何推送 main 的改版若弄丢监测资产，CI 直接失败。
# 监测为 GitHub Actions 主跑（live-monitor.yml）+ 错峰看门狗（live-monitor-watchdog.yml）
# + 本机 /etc/cron.d/afei-live-monitor 热备三路互备，心跳过期 3 分钟本地接管、10 分钟看门狗唤醒；
# 改版时不得删除或停用这些工作流、cron 配置、monitor-state 分支的台账镜像与当日快照。
# 云端续期与 飞.json 备份为 .github/workflows/cloud-backup.yml + /etc/cron.d/afei-cloud-backup 双活，
# 同样不得删除或停用。
import os, re, sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGES = ['index.html', 'app.html', 'plain.html', 'dhyj.html', 'dr-page.html', 'listen.html']
PROTECTED = ['tools/dy_monitor.py', 'tools/monitor_watchdog.py', 'tools/release.py', 'tools/cloud_auto_backup.py',
             '.github/workflows/live-monitor.yml', '.github/workflows/live-monitor-watchdog.yml',
             '.github/workflows/protect.yml', '.github/workflows/cloud-backup.yml']
PAGE_GUARDS = ['live-chron-css', 'MIN_LIVE_SEC=600', 'LIVE_AUTO_FEED', 'liveSyncFeed',
               'liveSoloCardHTML', 'liveEnabled', 'liveApplyGates', '#btnCoverLive{display:none}',
               'afei_admin_trust_v1', 'afei_daily_cover_v1', '__afeiClockOffset', 'purgeShell', 'BD_PERSONAS', 'bdGreetFor', '生日点歌已移除', 'LIVE_AUTO_FALLBACK', 'cloudBackupState', 'afeiVaultAuto']


def read(f):
    with open(os.path.join(REPO, f), encoding='utf-8') as fp:
        return fp.read()


def current_version():
    m = re.search(r"const VERSION = '([^']+)'", read('sw.js'))
    return m.group(1) if m else ''


def check():
    errors = []
    v = current_version()
    if not re.match(r'^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$', v):
        errors.append('sw.js 无法读取合法 VERSION')
    for f in PAGES:
        s = read(f)
        m = re.search(r'<meta name="app-ver" content="([^"]+)"', s)
        if not m or m.group(1) != v:
            errors.append('%s app-ver=%s 与 sw.js VERSION=%s 不一致' % (f, m.group(1) if m else '缺失', v))
    idx = read('index.html')
    if ('BUILD_UPD="%s"' % v) not in idx:
        errors.append('index.html BUILD_UPD 与 VERSION 不一致')
    dv, dt = v[:10].replace('-', '.'), v[11:]
    if ('data-ver-date>%s</b><em data-ver-time>%s</em>' % (dv, dt)) not in idx:
        errors.append('封面印章日期时间与 VERSION 不一致')
    for f in PROTECTED:
        if not os.path.exists(os.path.join(REPO, f)):
            errors.append('受保护资产缺失：' + f)
    # live_auto.csv 自 2027-01-01 起由自动监测生成；一旦存在就必须是有效台账
    csvp = os.path.join(REPO, 'live_auto.csv')
    if os.path.exists(csvp):
        head = open(csvp, encoding='utf-8-sig').readline()
        if '日期' not in head or '时长秒' not in head:
            errors.append('live_auto.csv 表头异常')
    for f in ['index.html', 'app.html', 'plain.html']:
        s = read(f)
        for k in PAGE_GUARDS:
            if k not in s:
                errors.append('%s 台账保护标记缺失：%s' % (f, k))
    if errors:
        print('[RELEASE CHECK FAILED]')
        for e in errors:
            print(' - ' + e)
        return 1
    print('[RELEASE CHECK OK] version=%s · 六页/SW/印章一致 · 受保护资产齐全' % v)
    return 0


def bump(v):
    if not re.match(r'^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$', v):
        print('版本格式应为 YYYY-MM-DD HH:MM')
        return 2
    old = current_version()
    dv, dt = v[:10].replace('-', '.'), v[11:]
    old_dv, old_dt = old[:10].replace('-', '.'), old[11:]
    files = ['sw.js'] + PAGES
    for f in files:
        p = os.path.join(REPO, f)
        s = open(p, encoding='utf-8').read()
        s = s.replace(old, v)
        if f in PAGES:
            s = s.replace('data-ver-date>%s</b><em data-ver-time>%s</em>' % (old_dv, old_dt),
                          'data-ver-date>%s</b><em data-ver-time>%s</em>' % (dv, dt))
        open(p, 'w', encoding='utf-8').write(s)
    print('版本已同步：%s -> %s（%d 个文件）' % (old, v, len(files)))
    return check()


if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'check'
    if cmd == 'check':
        sys.exit(check())
    elif cmd == 'bump' and len(sys.argv) > 2:
        sys.exit(bump(sys.argv[2].strip()))
    elif cmd == 'version':
        print(current_version())
        sys.exit(0)
    else:
        print('用法: tools/release.py check | bump "YYYY-MM-DD HH:MM" | version')
        sys.exit(2)
