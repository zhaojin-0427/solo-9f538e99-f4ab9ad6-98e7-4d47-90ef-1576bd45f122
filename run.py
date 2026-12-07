"""本地 / Docker 启动入口。

环境变量：
  HOST（默认 0.0.0.0） PORT（默认 8000）
  DATA_DIR（默认 ./data，Docker 中为 /app/data）
  SERVER（waitress 或 flask，默认 waitress）
"""

import os

from app import create_app

app = create_app()


def main() -> None:
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8000"))
    server = os.environ.get("SERVER", "waitress").lower()

    # 首次启动自动准备演示工程（可用 SEED_DEMO=0 关闭）
    if os.environ.get("SEED_DEMO", "1") != "0":
        try:
            app.config["STORE"].ensure_demo()
            print("[sign-window-coord] demo project ready (id=demo-training)")
        except Exception as exc:  # 演示数据失败不应阻止服务启动
            print(f"[sign-window-coord] demo seed skipped: {exc}")

    if server == "flask":
        print(f"[sign-window-coord] Flask dev server on http://{host}:{port}")
        app.run(host=host, port=port, threaded=True, debug=False)
    else:
        from waitress import serve
        print(f"[sign-window-coord] Waitress on http://{host}:{port}")
        serve(app, host=host, port=port, threads=8, channel_timeout=120)


if __name__ == "__main__":
    main()
