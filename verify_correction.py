"""运行清单入口：先跑业务回归（unittest），再跑《勘误样例》核验。

任一部分失败即以非零退出，便于 .pointwise-runtime.json 的单条 verify 串联。
"""
import subprocess
import sys


def main() -> int:
    steps = (
        [sys.executable, '-B', 'check_project.py'],
        [sys.executable, '-B', '-m', 'samples.correction_case', 'verify'],
    )
    for command in steps:
        print('$ ' + ' '.join(command), flush=True)
        result = subprocess.run(command)
        if result.returncode != 0:
            return result.returncode
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
