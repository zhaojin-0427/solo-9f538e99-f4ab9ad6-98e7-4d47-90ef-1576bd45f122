"""Flask 应用工厂。"""

from __future__ import annotations

import os
from pathlib import Path

from flask import Flask

from .storage import ProjectStore


def create_app(data_dir: str | Path | None = None) -> Flask:
    root = Path(__file__).resolve().parent.parent
    data_dir = data_dir or os.environ.get("DATA_DIR") or (root / "data")
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)

    app = Flask(
        __name__,
        template_folder=str(Path(__file__).resolve().parent / "templates"),
        static_folder=str(Path(__file__).resolve().parent / "static"),
    )
    app.config["DATA_DIR"] = str(data_dir)
    app.config["STORE"] = ProjectStore(data_dir)
    app.config["MAX_CONTENT_LENGTH"] = 512 * 1024 * 1024  # 512MB 上传上限
    app.config["JSON_AS_ASCII"] = False

    from . import routes  # noqa: E402
    app.register_blueprint(routes.bp)

    return app
