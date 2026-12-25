"""Retain official rendering data separately from model prompt history."""
import copy
import json
import re
import time
from contextlib import closing


RENDER_FIELDS = frozenset({
    'model_dil_v2', 'model_dil', 'content_references', 'view_state',
    'citations', 'safe_urls', 'code_blocks', 'genui_components', 'source_format',
})


def capture(message, source=None):
    metadata = message.get('metadata') or {}
    if not isinstance(metadata, dict):
        metadata = {}
    result = {'native_render_version': 1, 'native_render_metadata': {
        name: copy.deepcopy(value) for name, value in metadata.items() if name in RENDER_FIELDS
    }}
    model = metadata.get('model_slug')
    if isinstance(model, str) and re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}', model):
        result['native_model'] = model
    if source:
        result['native_source_conversation_id'] = source
    return result


def restore_legacy(proxy, app, owner, cid):
    """Best-effort additive upgrade; failed reads never remove local history."""
    conversation = app.conversation(owner, cid)  # Authorize before any remote read.
    now = time.time()
    wanted = [message for message in conversation['all_messages']
              if message['role'] == 'assistant' and message['status'] == 'complete'
              and (message['meta'].get('source') == 'native_import'
                   or message['meta'].get('native_upstream'))
              and not message['meta'].get('native_render_version')
              and now - message['meta'].get('native_render_checked_at', 0) > 3600]
    if not wanted:
        return
    sources = [message['meta'].get('native_source_conversation_id') for message in wanted]
    sources.append(cid)
    with closing(app.db()) as connection:
        sources.extend(row[0] for row in connection.execute(
            'SELECT remote_id FROM native_conversation_aliases WHERE local_id=? AND owner=? ORDER BY created DESC',
            (cid, owner)))
    sources = list(dict.fromkeys(source for source in sources if isinstance(source, str)
                                and re.fullmatch(r'[a-f0-9-]{36}', source)))[:3]
    restored = {}
    deadline = time.monotonic() + 3
    for source in sources:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        connection = None
        try:
            connection, response = proxy.gateway('GET', '/__codex-api/conversations/' + source,
                                                  incoming=False, timeout=remaining)
            if response.status != 200:
                continue
            raw = response.read(4 * 1024 * 1024 + 1)
            if len(raw) > 4 * 1024 * 1024:
                continue
            document = json.loads(raw)
            if not isinstance(document, dict):
                continue
            mapping = document.get('mapping')
            messages = [node.get('message') for node in mapping.values() if isinstance(node, dict)] \
                if isinstance(mapping, dict) else document.get('messages', [])
            for message in messages or []:
                if not isinstance(message, dict) or not isinstance(message.get('author'), dict) \
                        or message['author'].get('role') != 'assistant':
                    continue
                metadata = message.get('metadata') or {}
                if message.get('channel') not in (None, 'final') \
                        or message.get('status') not in (None, 'finished_successfully') \
                        or not isinstance(metadata, dict) \
                        or metadata.get('is_visually_hidden_from_conversation'):
                    continue
                for local in wanted:
                    original_id = local['meta'].get('original_id', local['id'])
                    if message.get('id') == original_id:
                        restored[local['id']] = capture(message, source)
            if len(restored) == len(wanted):
                break
        except Exception:
            # The local copy remains authoritative if the original is unavailable.
            continue
        finally:
            if connection:
                connection.close()
    with app.db() as connection:
        for message in wanted:
            row = connection.execute(
                'SELECT t.meta FROM turns t JOIN conversations c ON c.id=t.conversation '
                'WHERE t.id=? AND t.owner=? AND c.owner=? AND c.deleted=0 AND t.status=?',
                (message['id'], owner, owner, 'complete')).fetchone()
            if row is None:
                continue
            metadata = app.unpack(row['meta'])
            if metadata.get('native_render_version'):
                continue
            metadata.update(restored.get(message['id'], {'native_render_checked_at': now}))
            connection.execute('UPDATE turns SET meta=? WHERE id=? AND owner=?',
                               (app.pack(metadata), message['id'], owner))
