"""Application shell: equivalent handlers with explicit dynamic dependencies."""
from __future__ import annotations

from pathlib import Path
from collections.abc import Mapping
from fastapi import HTTPException
from fastapi.responses import FileResponse, Response


def resolve_web_dist(workspace_root: Path, environment: Mapping[str, str]) -> Path:
    """Select this instance's build without falling back to another environment."""
    configured = environment.get("DSH_WEB_DIST", "").strip()
    if not configured:
        return workspace_root / "apps" / "web" / "dist"
    selected = Path(configured)
    if not selected.is_absolute():
        raise ValueError("DSH_WEB_DIST must be an absolute path")
    return selected


def create_handlers(*,
    get_WEB_DIST,
    get_version,
    get_WEB_SELECTION=None,
):
    def selected_file(name, media_type):
        if get_WEB_SELECTION is None:
            return None
        selection = get_WEB_SELECTION()
        from .web_selection import WebSelectionUnavailable
        try:
            current = selection.current()
            if selection.read_selection is None:
                return None
            raw = current.read(name)
            return Response(raw, media_type=media_type, headers={"Cache-Control": "no-cache, no-store, must-revalidate"})
        except (WebSelectionUnavailable, FileNotFoundError) as error:
            raise HTTPException(status_code=503, detail="当前前端构建不可用", headers={"Cache-Control": "no-store"}) from error

    def root():
        """首页：生产环境返回产品前端（数智员工系统），无构建产物时明确返回503，不恢复已取消面板。

    强制 no-cache：index.html 引用的 js/css 文件名带内容 hash，缓存 index.html 会让浏览器
    一直指向旧 hash（旧文件已被新 build 删除），导致前端加载旧代码或白屏。故 index.html 必须
    每次请求都重新拉取，js/css 自身可走 etag 条件缓存。
    """
        selected = selected_file('index.html', 'text/html')
        if selected is not None:
            return selected
        index = get_WEB_DIST() / "index.html"
        if index.exists():
            return FileResponse(index, headers={"Cache-Control": "no-cache, no-store, must-revalidate"})
        raise HTTPException(status_code=503, detail="产品前端尚未构建，请先在 apps/web 运行 npm run build", headers={"Cache-Control": "no-store"})


    def web_logo():
        """产品前端根级静态文件（logo.png 等，构建产物 dist 根）。"""
        selected = selected_file('logo.png', 'image/png')
        if selected is not None:
            return selected
        p = get_WEB_DIST() / "logo.png"
        if p.exists():
            return FileResponse(p)
        raise HTTPException(status_code=404, detail="logo 不存在")


    def web_build_manifest():
        """Serve only this instance's selected build manifest for update detection."""
        selected = selected_file('build-manifest.json', 'application/json')
        if selected is not None:
            return selected
        manifest = get_WEB_DIST() / "build-manifest.json"
        if manifest.is_file():
            return FileResponse(manifest, media_type="application/json", headers={"Cache-Control": "no-store"})
        raise HTTPException(status_code=404, detail="构建清单不存在", headers={"Cache-Control": "no-store"})


    def health():
        return {"status": "ok", "service": "数字员工系统", "version": get_version()}


    return {
        'root': root,
        'web_logo': web_logo,
        'web_build_manifest': web_build_manifest,
        'health': health,
    }
