# -*- coding: utf-8 -*-
# Runs the whole standalone test suite in separate processes.
#
# Usage:
#   python3 tests/run_all.py            # all suites
#   python3 tests/run_all.py features_test storage_test
#   python3 tests/run_all.py --list
#
# Every suite gets its own working directory, ports and server; the real
# storage/ is never touched. Exit code is 1 when at least one check fails.
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from testlib import pick_ports, port_free

# name, script, preferred port (or None for an ephemeral one)
SUITES = [
    ('http_test', 'http_test.py', 18099),
    ('client_test', 'client_test.py', None),
    ('storage_test', 'storage_test.py', 18097),
    ('features_test', 'features_test.py', None),
    ('it_test', 'it_test.py', 18095),
    ('reliability_test', 'reliability_test.py', 18096),
    ('sync_test', 'sync_test.py', 18098),
]


def suiteEnv(name, script, defaultPort):
    env = dict(os.environ)
    if name == 'http_test':
        # http_test needs two consecutive ports (PORT and PORT+1)
        base = None
        start = int(defaultPort or 18099)
        for candidate in range(start, start + 300):
            if port_free(candidate) and port_free(candidate + 1):
                base = candidate
                break
        if base is None:
            ports = pick_ports(2)
            base = ports[0]
        env['PA_HTTP_TEST_PORT'] = str(base)
    elif name in ('it_test', 'reliability_test', 'storage_test',
                  'sync_test'):
        # these suites accept PA_TEST_PORT; pick a free one explicitly
        env['PA_TEST_PORT'] = str(pick_ports(
            1, default=defaultPort or 18095)[0])
    return env


def readSuiteSummary(name, output):
    ok = len(re.findall(r'^ok\s+', output, re.M))
    bad = len(re.findall(r'^FAIL\s+', output, re.M))
    m = re.search(r'checks:\s*(\d+),\s*failed:\s*(\d+)', output)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.search(r'FAILS:\s*\[(.*?)\]', output)
    if m:
        failed = 0 if not m.group(1).strip() else \
            len([x for x in m.group(1).split(',') if x.strip()])
        return ok + failed, failed
    return ok + bad, bad


def main(argv):
    names = [a for a in argv if not a.startswith('-')]
    if '--list' in argv or '-l' in argv:
        for name, script, port in SUITES:
            print('%-20s %s%s' % (
                name, script,
                '' if port is None else '  (port %s)' % port))
        return 0
    selected = []
    for item in SUITES:
        if not names or item[0] in names or item[0].replace('_test', '') in names:
            selected.append(item)
    unknown = [n for n in names
               if n not in [x[0] for x in SUITES] and
               (n + '_test') not in [x[0] for x in SUITES]]
    if unknown:
        print('unknown suites: %s' % ', '.join(unknown))
        return 2
    if not selected:
        print('nothing to run')
        return 2
    logDir = os.environ.get('PA_TEST_LOGDIR') or \
        '/tmp/photoalbum_test_logs'
    os.makedirs(logDir, exist_ok=True)
    print('Project: %s' % ROOT)
    print('Logs:    %s' % logDir)
    print('')
    failedSuites = []
    totalChecks = 0
    totalFailed = 0
    for name, script, port in selected:
        scriptPath = os.path.join(HERE, script)
        if not os.path.isfile(scriptPath):
            print('MISSING %s' % scriptPath)
            failedSuites.append(name)
            continue
        env = suiteEnv(name, script, port)
        started = time.time()
        print('== %s ...' % name, end=' ')
        sys.stdout.flush()
        try:
            proc = subprocess.run(
                [sys.executable, '-u', scriptPath],
                cwd=ROOT, env=env,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                timeout=int(os.environ.get('PA_TEST_TIMEOUT', 300)))
            output = proc.stdout.decode('utf-8', 'replace')
            code = proc.returncode
        except subprocess.TimeoutExpired as e:
            output = (e.stdout or b'').decode('utf-8', 'replace')
            code = 124
        elapsed = time.time() - started
        logPath = os.path.join(logDir, '%s.log' % name)
        with open(logPath, 'w', encoding='utf-8') as f:
            f.write(output)
        checks, bad = readSuiteSummary(name, output)
        totalChecks += checks
        totalFailed += bad
        if code == 0 and bad == 0:
            print('OK   %d checks, %.1fs' % (checks, elapsed))
        else:
            failedSuites.append(name)
            print('FAIL exit=%d, %d/%d failed, %.1fs' % (
                code, bad, checks, elapsed))
            lines = output.splitlines()
            tail = lines[-25:] if len(lines) > 25 else lines
            for line in tail:
                print('   | %s' % line)
            print('   log: %s' % logPath)
    print('')
    print('Suites: %d, failed suites: %d; checks: %d, failed checks: %d' % (
        len(selected), len(failedSuites), totalChecks, totalFailed))
    if failedSuites:
        print('FAILED SUITES: %s' % ', '.join(failedSuites))
    return 1 if failedSuites else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
