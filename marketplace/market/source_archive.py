"""Return the release source to network users under the AGPL."""
import hashlib
import io
import zipfile
from pathlib import Path

from django.conf import settings
from django.http import HttpResponse
from django.views.decorators.http import require_GET


@require_GET
def download_source(request):
    root = Path(settings.ROOT).resolve()
    try:
        manifest = (root / 'SOURCE-FILES.sha256').read_bytes()
        output = io.BytesIO()
        with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            for line in manifest.decode().splitlines():
                expected, name = line.split('  ', 1)
                path = root / name
                if path.resolve() != path or not path.is_relative_to(root) or path == root:
                    raise ValueError('Invalid manifested path')
                content = path.read_bytes()
                if hashlib.sha256(content).hexdigest() != expected:
                    raise ValueError('The installed files differ from the release manifest')
                archive.writestr('marketplace/' + name, content)
            archive.writestr('marketplace/SOURCE-FILES.sha256', manifest)
    except (OSError, ValueError, UnicodeError):
        return HttpResponse('Source verification failed; contact the operator.', status=503)
    response = HttpResponse(output.getvalue(), content_type='application/zip')
    response['Content-Disposition'] = 'attachment; filename="moss-marketplace-source.zip"'
    return response
