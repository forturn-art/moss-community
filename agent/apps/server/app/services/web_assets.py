"""Compress only public built assets, never authenticated APIs or SSE."""
from starlette.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware
from starlette.datastructures import Headers
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response

class WebAssets(StaticFiles):
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        # Same semantic file across encodings; weak validator and Vary also on 304.
        if "etag" in response.headers and not response.headers["etag"].startswith("W/"):
            response.headers["etag"] = "W/" + response.headers["etag"]
        response.headers["Cache-Control"] = "public, no-cache"
        response.headers["Vary"] = "Accept-Encoding"
        return response

class AssetGZipMiddleware(GZipMiddleware):
    async def __call__(self, scope, receive, send):
        if scope['type'] == 'http':
            encoding = Headers(scope=scope).get('accept-encoding', '')
            allowed = False
            for item in encoding.split(','):
                parts = [part.strip().lower() for part in item.split(';')]
                if parts[0] != 'gzip':
                    continue
                try:
                    quality = next((float(p[2:]) for p in parts[1:] if p.startswith('q=')), 1.0)
                    allowed = 0 < quality <= 1
                except ValueError:
                    allowed = False
                break
            scope = {**scope, 'headers': [(k, v) for k, v in scope['headers'] if k.lower() != b'accept-encoding'] + [(b'accept-encoding', b'gzip' if allowed else b'identity')]}
        await super().__call__(scope, receive, send)

def create_web_assets(directory):
    return AssetGZipMiddleware(WebAssets(directory=str(directory)), minimum_size=1024, compresslevel=6)


class SelectedWebAssets:
    """Mounted public files from one trusted selection, with legacy fallback."""
    def __init__(self, selection, prefix=None):
        self.selection = selection
        self.prefix = prefix

    def _resolve(self, relative):
        if self.prefix is not None and self.selection.read_selection is None:
            current = self.selection.current()
            if self.selection.read_selection is None:
                directory = current.path / self.prefix
                if directory.is_dir():
                    return WebAssets(directory=str(directory))
                return Response(status_code=404)
        if self.prefix is not None:
            return self.selection.resource(f'{self.prefix}/{relative}')
        build_id, separator, name = relative.partition('/')
        if not separator or not build_id:
            return Response(status_code=404)
        return self.selection.resource(name, build_id=build_id)

    async def __call__(self, scope, receive, send):
        from .web_selection import WebSelectionUnavailable
        path = scope.get('path', '')
        root = scope.get('root_path', '')
        if root and path.startswith(root + '/'):
            path = path[len(root):]
        relative = path.lstrip('/')
        if scope.get('method') not in {'GET', 'HEAD'}:
            await Response(status_code=405, headers={'Allow': 'GET, HEAD'})(scope, receive, send)
            return
        try:
            # Selection can read the journal, walk a new build, and hash the requested file.
            response = await run_in_threadpool(self._resolve, relative)
        except WebSelectionUnavailable:
            response = Response(status_code=503, headers={'Cache-Control': 'no-store'})
        if isinstance(response, Response) and response.status_code == 200:
            if Headers(scope=scope).get('if-none-match') == response.headers.get('etag'):
                headers = dict(response.headers)
                # A cache hit has no body to frame on the HTTP connection.
                headers.pop('content-length', None)
                response = Response(status_code=304, headers=headers)
            elif scope.get('method') == 'HEAD':
                response = Response(headers=dict(response.headers))
        await response(scope, receive, send)


def create_selected_assets(selection, prefix=None):
    return AssetGZipMiddleware(SelectedWebAssets(selection, prefix), minimum_size=1024, compresslevel=6)

class PublicStaticAssetCompression:
    """Compress published plugin code; all business endpoints keep their original transport."""
    def __init__(self, app):
        import re
        self.app = app
        self.asset_path = re.compile(r'^/api/v1/hosted-plugins/[^/]+/assets/(?:[^/]+/)*[^/]+\.(?:js|css)$')
        self.sdk_paths = {'/api/v1/hosted-plugins/_api-client.js', '/api/v1/hosted-plugins/_client.js', '/api/v1/hosted-plugins/_theme.css'}

    async def __call__(self, scope, receive, send):
        path = scope.get('path', '')
        if scope['type'] != 'http' or scope.get('method') not in {'GET', 'HEAD'} or not (path in self.sdk_paths or self.asset_path.fullmatch(path)):
            await self.app(scope, receive, send)
            return
        from starlette.datastructures import MutableHeaders
        skip_encoding = False

        async def public_asset(inner_scope, inner_receive, inner_send):
            async def start(message):
                nonlocal skip_encoding
                if message['type'] == 'http.response.start':
                    headers = MutableHeaders(scope=message)
                    media = headers.get('content-type', '').split(';', 1)[0].lower()
                    eligible = message['status'] == 304 or (message['status'] == 200 and media in {'text/javascript', 'application/javascript', 'text/css'})
                    if eligible:
                        headers.add_vary_header('Accept-Encoding')
                        if 'etag' in headers and not headers['etag'].startswith('W/'):
                            headers['etag'] = 'W/' + headers['etag']
                    elif 'content-encoding' not in headers:
                        # Prevent Starlette gzip from transforming errors or partial/non-code responses.
                        headers['content-encoding'] = 'identity'
                        skip_encoding = True
                await inner_send(message)
            await self.app(inner_scope, inner_receive, start)

        async def outgoing(message):
            if skip_encoding and message['type'] == 'http.response.start':
                headers = MutableHeaders(scope=message)
                del headers['content-encoding']
            await send(message)

        await AssetGZipMiddleware(public_asset, minimum_size=1024, compresslevel=6)(scope, receive, outgoing)
