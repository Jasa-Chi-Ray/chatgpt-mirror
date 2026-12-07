"""Fixed, integrity-checked PDF renderer assets for active public snapshots."""
import hashlib
import threading
from functools import lru_cache

import requests
from django.http import HttpResponse

RESOURCES = {
    'pdf.min.mjs': 'cfc0e86f5e5a821d081c98d249123048590aa6d806372793c1e727baf82030cf',
    'pdf.worker.min.mjs': 'a8d200fdf60c66446a5ad28ee255400108a7cb57787d0a0d81a6063056824269',
}
_lock = threading.Lock()


@lru_cache(maxsize=2)
def renderer_resource(name):
    expected = RESOURCES[name]
    # No client header, Cookie, credential or environment proxy is forwarded.
    with requests.Session() as client:
        client.trust_env = False
        with client.get('https://cdn.jsdelivr.net/npm/pdfjs-dist@5.5.207/build/' + name,
                        stream=True, timeout=(5, 20), allow_redirects=False) as response:
            if response.status_code != 200:
                raise ValueError('PDF renderer unavailable')
            content = bytearray()
            for chunk in response.iter_content(65536):
                content.extend(chunk)
                if len(content) > 2 * 1024 * 1024:
                    raise ValueError('PDF renderer exceeds size allowance')
    if hashlib.sha256(content).hexdigest() != expected:
        raise ValueError('PDF renderer integrity check failed')
    return bytes(content)


def public_pdf_resource(request, token, asset_id, name):
    from .sharing import active_snapshot, public_headers
    if request.method not in ('GET', 'HEAD'):
        return public_headers(HttpResponse(status=405))
    snapshot = active_snapshot(token)
    if name not in RESOURCES or snapshot is None or not snapshot.assets.filter(
            pk=asset_id, content_type='application/pdf').exists():
        return public_headers(HttpResponse(status=404))
    try:
        with _lock:
            data = renderer_resource(name)
    except (requests.RequestException, ValueError):
        return public_headers(HttpResponse('PDF 预览组件暂不可用，请稍后重试', status=503))
    response = public_headers(HttpResponse(data, content_type='text/javascript; charset=utf-8'))
    response['Content-Security-Policy'] = "default-src 'none'; script-src 'self'; connect-src 'self'"
    return response
