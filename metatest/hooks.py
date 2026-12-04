"""장애 유발·복구 같은 외부 동작 실행.

hook 형식 (설정 파일):
  {type: sim,    command: "DOWN", admin: "127.0.0.1:9101"}   모의 서버 관리 포트에 명령
  {type: shell,  command: "ssh fep01 'sudo systemctl stop fep'"}  셸 명령
  {type: manual, message: "주회선 케이블을 분리한 뒤 Enter"}     사람이 직접 수행 후 Enter
"""
import asyncio
import subprocess


async def run_hook(hook, log=print):
    if not hook:
        return
    if isinstance(hook, list):
        for h in hook:
            await run_hook(h, log)
        return
    t = hook.get("type", "shell")
    if t == "sim":
        host, port = hook.get("admin", "127.0.0.1:9101").rsplit(":", 1)
        reader, writer = await asyncio.open_connection(host, int(port))
        writer.write((hook["command"] + "\n").encode())
        await writer.drain()
        resp = (await reader.readline()).decode().strip()
        writer.close()
        log(f"  [모의 서버] {hook['command']} -> {resp}")
    elif t == "shell":
        log(f"  [셸] {hook['command']}")
        p = await asyncio.to_thread(subprocess.run, hook["command"], shell=True,
                                    capture_output=True, text=True, timeout=hook.get("timeout_sec", 120))
        if p.returncode != 0:
            log(f"  [셸] 종료코드 {p.returncode}: {p.stderr.strip()[:300]}")
    elif t == "manual":
        await asyncio.to_thread(input, f"  >>> {hook.get('message', '수동 조치 후 Enter')} ")
    elif t == "sleep":
        await asyncio.sleep(float(hook.get("seconds", 1)))
    else:
        raise ValueError(f"알 수 없는 hook type: {t}")


def shell_number(command):
    """숫자 하나를 출력하는 셸 명령(예: CPU 사용률)을 실행해 값을 돌려준다."""
    try:
        p = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=30)
        return float(p.stdout.strip().split()[-1].rstrip("%"))
    except Exception:
        return None
