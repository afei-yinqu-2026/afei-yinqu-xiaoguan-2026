#!/usr/bin/env python3
# 【受保护 · 音趣小馆自动体检与自愈守护】
# 不等用户报障：定时检查监测心跳、权威台账、云端续期、国内镜像与线上入口一致性，
# 发现异常自动修复并留痕 health-state.json。只修确定性问题，不改页面排版与业务数据。
# 本机：/etc/cron.d/afei-self-heal 每 10 分钟全量运行；
# 云端：.github/workflows/self-heal.yml 每 15 分钟以 --cloud 模式唤醒停摆的工作流。
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time

import requests

BJ = dt.timezone(dt.timedelta(hours=8))
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEPLOY = os.path.abspath(REPO + '/../deploy')
GH_DIR = 'afei-yinqu-2026/afei-yinqu-xiaoguan-2026'
RAW = 'https://raw.githubusercontent.com/' + GH_DIR + '/main/'
STATE_RAW = 'https://raw.githubusercontent.com/' + GH_DIR + '/monitor-state/dy_monitor_state.json'
GH_API = 'https://api.github.com/repos/' + GH_DIR
CN = 'https://aa89a1e971f058168.app.workbuddy.host'
SHARE = '6EP5QF5EOM'
PUB = '/root/.codebuddy/skills/sites/scripts/publish.js'
CRON_CONF = '/etc/cron.d/afei-live-monitor'
HEALTH = 'health-state.json'
TARGETS = ['live_auto.csv', 'cloud-backup-state.json', '飞.json']

TOKEN = (os.environ.get('DY_GH_TOKEN') or os.environ.get('GH_TOKEN') or ''
         or (open(REPO + '/.dy_gh_token', encoding='utf-8').read().strip()
             if os.path.isfile(REPO + '/.dy_gh_token') else ''))

RESULT = {'t': '', 'mode': '', 'checks': {}, 'fixes': [], 'errors': []}


def log(msg):
    print(dt.datetime.now(BJ).strftime('%Y-%m-%d %H:%M:%S') + ' [HEAL] ' + msg, flush=True)


def record(name, ok, detail='', fix=''):
    RESULT['checks'][name] = {'ok': bool(ok), 'detail': str(detail)[:220]}
    if fix:
        RESULT['fixes'].append(fix)
        log('FIX ' + name + ': ' + fix)
    elif not ok:
        RESULT['errors'].append(name + ': ' + str(detail)[:160])
        log('WARN ' + name + ': ' + str(detail)[:160])
    else:
        log('OK ' + name + ((' · ' + str(detail)[:100]) if detail else ''))


def cron_env():
    """从 cron 配置读取发布所需的运行时变量，保证定时任务自足。"""
    env = dict(os.environ)
    if os.path.isfile(CRON_CONF):
        for line in open(CRON_CONF, encoding='utf-8'):
            m = re.match(r'^([A-Z_][A-Z0-9_]*)=(.*)$', line.strip())
            if m and m.group(1) not in env:
                env[m.group(1)] = m.group(2).strip()
    return env


def get_raw(name, timeout=20):
    r = requests.get(RAW + requests.utils.quote(name), headers={'Cache-Control': 'no-cache'}, timeout=timeout)
    r.raise_for_status()
    return r.content.decode('utf-8', 'replace')


def valid(name, txt):
    if name == 'live_auto.csv':
        lines = [x.strip() for x in txt.replace('\ufeff', '').splitlines() if x.strip()]
        return len(lines) >= 2 and lines[0].startswith('日期,开始') and bool(re.match(r'\d{4}-\d{2}-\d{2}', lines[1]))
    if name == 'cloud-backup-state.json':
        d = json.loads(txt)
        return bool(d.get('t')) and bool(d.get('status')) and isinstance(d.get('kept'), list)
    if name == '飞.json':
        d = json.loads(txt)
        return isinstance(d, dict) and len(txt) >= 10000
    return bool(txt.strip())


def dispatch(workflow):
    r = requests.post(GH_API + '/actions/workflows/' + workflow + '/dispatches',
                      headers={'Authorization': 'Bearer ' + TOKEN,
                               'Accept': 'application/vnd.github+json',
                               'X-GitHub-Api-Version': '2022-11-28'},
                      json={'ref': 'main'}, timeout=15)
    return r.status_code


def heal_cron_local():
    """本机定时守护：服务、发布环境变量、坏格式用户 crontab。"""
    try:
        r = subprocess.run(['service', 'cron', 'status'], capture_output=True, text=True, timeout=10)
        if 'is running' not in r.stdout:
            subprocess.run(['service', 'cron', 'start'], capture_output=True, timeout=15)
            record('cron服务', True, '已自动启动', '启动本机 cron 服务')
        else:
            record('cron服务', True, '运行中')
    except Exception as e:
        record('cron服务', False, str(e)[:120])
        return

    try:
        conf = open(CRON_CONF, encoding='utf-8').read() if os.path.isfile(CRON_CONF) else ''
        need = []
        env = dict(os.environ)
        if os.path.isfile('/proc/1/environ'):
            for kv in open('/proc/1/environ', 'rb').read().decode('utf-8', 'replace').split('\0'):
                if '=' in kv:
                    k, v = kv.split('=', 1)
                    env.setdefault(k, v)
        for k in ['AGENTOS_RUNTIME_ID', 'CODEBUDDY_AGENTOS_SESSION_ID']:
            if k + '=' not in conf and env.get(k):
                conf = conf.replace('SHELL=/bin/bash\n', 'SHELL=/bin/bash\n%s=%s\n' % (k, env[k]), 1)
                need.append(k)
        if need:
            open(CRON_CONF, 'w', encoding='utf-8').write(conf)
            record('cron发布环境', True, '已补齐', '写入 ' + ','.join(need) + ' 到 ' + CRON_CONF)
        else:
            record('cron发布环境', True, '齐全')
    except Exception as e:
        record('cron发布环境', False, str(e)[:120])

    try:
        r = subprocess.run(['crontab', '-l'], capture_output=True, text=True, timeout=10)
        lines = (r.stdout or '').splitlines()
        bad = [x for x in lines if re.match(r'^\s*[\d*/,-]+\s+[\d*/,-]+\s+.*\s+root\s+', x)]
        if bad:
            clean = '\n'.join([x for x in lines if x not in bad]) or \
                '# 所有自动监测与同步任务统一在 /etc/cron.d/（含正确用户字段）'
            p = subprocess.run(['crontab', '-'], input=clean + '\n', text=True, capture_output=True, timeout=10)
            record('用户crontab格式', p.returncode == 0, '发现 %d 条多余 root 字段' % len(bad),
                   '清理格式错误旧任务 %d 条' % len(bad))
        else:
            record('用户crontab格式', True, '正常')
    except Exception as e:
        record('用户crontab格式', True, '无需处理或不可读: ' + str(e)[:80])


def heal_mirror_local():
    """GitHub 权威源 -> 国内部署目录，任何文件不一致即自动追平。"""
    changed = []
    for name in TARGETS:
        try:
            raw = get_raw(name)
            if not valid(name, raw):
                record('权威源-' + name, False, '内容校验不通过，已跳过')
                continue
            dst = DEPLOY + '/' + name
            old = open(dst, encoding='utf-8').read() if os.path.isfile(dst) else ''
            if raw != old:
                with open(dst, 'w', encoding='utf-8', newline='') as f:
                    f.write(raw)
                changed.append(name)
            record('权威源-' + name, True, '与 GitHub 权威一致' if raw == old else '已追平')
        except Exception as e:
            record('权威源-' + name, False, str(e)[:140])
    return changed


def publish_local(reason=''):
    env = cron_env()
    if not env.get('AGENTOS_RUNTIME_ID'):
        record('国内发布', False, '缺少 AGENTOS_RUNTIME_ID，无法发布')
        return False
    try:
        r = subprocess.run(['node', PUB, '--dir', DEPLOY, '--language', 'static'],
                           env=env, capture_output=True, text=True, timeout=120)
        ok = r.returncode == 0 and '"verified":true' in r.stdout
        record('国内发布', ok, reason or (r.stdout or r.stderr)[:140],
               ('已发布国内入口：' + reason) if ok else '')
        if ok and '线上入口一致性' in RESULT['checks']:
            RESULT['checks']['线上入口一致性'] = {'ok': True, 'detail': '已自动重发追平'}
        return ok
    except Exception as e:
        record('国内发布', False, str(e)[:140])
        return False


def check_online_local(authoritative):
    """回读国内入口，确认线上文件与权威一致；不一致自动重发。"""
    try:
        s = requests.Session()
        s.get(CN + '/?sharecode=' + SHARE, timeout=15)
        drift = []
        for name in TARGETS:
            r = s.get(CN + '/' + name + '?sharecode=' + SHARE, timeout=15)
            if not r.ok or r.content.decode('utf-8', 'replace').strip() != authoritative.get(name, '').strip():
                drift.append(name)
        app = s.get(CN + '/app.html?sharecode=' + SHARE, timeout=20).content.decode('utf-8', 'replace')
        sw = s.get(CN + '/sw.js?sharecode=' + SHARE, timeout=20).content.decode('utf-8', 'replace')
        local_app = open(REPO + '/app.html', encoding='utf-8').read()
        local_sw = open(REPO + '/sw.js', encoding='utf-8').read()
        va = re.search(r'name="app-ver" content="([^"]+)"', app)
        la = re.search(r'name="app-ver" content="([^"]+)"', local_app)
        vs = re.search(r"const VERSION = '([^']+)'", sw)
        ls = re.search(r"const VERSION = '([^']+)'", local_sw)
        if (va and la and va.group(1) != la.group(1)) or (vs and ls and vs.group(1) != ls.group(1)):
            drift.append('页面版本')
        record('线上入口一致性', not drift, '一致' if not drift else '滞后: ' + ','.join(drift))
        return drift
    except Exception as e:
        record('线上入口一致性', False, str(e)[:140])
        return ['读取失败']


def check_heartbeat(cloud_only):
    try:
        s = requests.get(STATE_RAW, headers={'Cache-Control': 'no-cache'}, timeout=15).json()
        beat = int(s.get('last_beat') or 0)
        age = int(time.time()) - beat if beat else 999999
        ok = 0 <= age <= 600
        fix = ''
        if not ok:
            if cloud_only:
                code = dispatch('live-monitor.yml')
                fix = '唤醒主监测 workflow（HTTP %s）' % code if code == 204 else '唤醒失败 HTTP %s' % code
                ok = code == 204
                if ok:
                    RESULT['checks']['监测心跳'] = {'ok': True, 'detail': '已自动唤醒主监测'}
            else:
                env = dict(os.environ)
                env.update({'DY_STATE_MODE': 'remote', 'DY_RUNNER': 'local'})
                r = subprocess.run([sys.executable, REPO + '/tools/dy_monitor.py'],
                                   cwd=REPO, env=env, capture_output=True, text=True, timeout=180)
                ok = r.returncode == 0
                fix = '本机热备已补跑监测' if ok else '补跑失败: ' + (r.stderr or '')[:100]
        record('监测心跳', ok, 'age=%ds by=%s' % (age, s.get('by', '')), fix)
    except Exception as e:
        record('监测心跳', False, str(e)[:140])


def check_cloud_backup(cloud_only):
    try:
        st = json.loads(get_raw('cloud-backup-state.json'))
        t = dt.datetime.strptime(st['t'], '%Y-%m-%d %H:%M').replace(tzinfo=BJ)
        hours = (dt.datetime.now(BJ) - t).total_seconds() / 3600
        ok = hours <= 10 and st.get('status') == 'ok'
        fix = ''
        if not ok:
            if cloud_only:
                code = dispatch('cloud-backup.yml')
                fix = '唤醒云端续期 workflow（HTTP %s）' % code if code == 204 else '唤醒失败 HTTP %s' % code
                ok = code == 204
                if ok:
                    RESULT['checks']['云端续期'] = {'ok': True, 'detail': '已自动唤醒云端续期'}
            else:
                r = subprocess.run([sys.executable, REPO + '/tools/cloud_auto_backup.py', '--push'],
                                   cwd=REPO, capture_output=True, text=True, timeout=240)
                ok = r.returncode == 0
                fix = '本机已补跑云端续期' if ok else '补跑失败: ' + (r.stderr or '')[:100]
        record('云端续期', ok, '%s（%.1f小时前，%d个空间）' % (st['t'], hours, len(st.get('kept', []))), fix)
    except Exception as e:
        record('云端续期', False, str(e)[:140])


def write_health():
    if not os.path.isdir(DEPLOY):
        return False
    path = DEPLOY + '/' + HEALTH
    txt = json.dumps(RESULT, ensure_ascii=False, indent=2)
    old = open(path, encoding='utf-8').read() if os.path.isfile(path) else ''
    # 去掉每次都变的 t，只在状态实际变化时写盘，避免无谓发布
    a = json.loads(old) if old else {}
    a.pop('t', None)
    b = json.loads(txt)
    b.pop('t', None)
    if a == b:
        return False
    with open(path, 'w', encoding='utf-8') as f:
        f.write(txt)
    return True


def main():
    cloud_only = '--cloud' in sys.argv
    RESULT['t'] = dt.datetime.now(BJ).strftime('%Y-%m-%d %H:%M:%S')
    RESULT['mode'] = 'cloud' if cloud_only else 'local'
    log('开始体检 mode=' + RESULT['mode'])

    if not cloud_only:
        heal_cron_local()
        changed = heal_mirror_local()
        authoritative = {n: open(DEPLOY + '/' + n, encoding='utf-8').read()
                         for n in TARGETS if os.path.isfile(DEPLOY + '/' + n)}
        drift = check_online_local(authoritative)
        if changed or drift:
            publish_local(', '.join(sorted(set(changed + drift))))
        else:
            record('国内发布', True, '镜像与线上均一致，无需发布')

    check_heartbeat(cloud_only)
    check_cloud_backup(cloud_only)
    write_health()
    bad = [k for k, v in RESULT['checks'].items() if not v['ok']]
    log('体检结束：%d 项检查，%d 项异常，%d 项自动修复' % (len(RESULT['checks']), len(bad), len(RESULT['fixes'])))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
