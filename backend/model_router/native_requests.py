"""Validation shared by native requests and conversation imports."""
from urllib.parse import urlsplit

from server import Fault


def same_origin(headers):
    if headers.get('Sec-Fetch-Site') not in (None, 'same-origin', 'none'):
        return False
    origin = headers.get('Origin')
    if origin is None:
        return headers.get('Sec-Fetch-Site') == 'same-origin'
    host = headers.get('Host', '')
    if any(char.isspace() or char == '\\' for char in origin + host):
        return False
    try:
        source = urlsplit(origin)
        destination = urlsplit(source.scheme + '://' + host)
        for value in (source, destination):
            if (value.scheme not in ('http', 'https') or not value.hostname or
                    value.username is not None or value.password is not None or
                    value.path not in ('', '/') or value.query or value.fragment):
                return False
        default_port = 443 if source.scheme == 'https' else 80
        return (source.hostname.lower(), source.port or default_port) == (destination.hostname.lower(), destination.port or default_port)
    except (ValueError, TypeError):
        return False


def conversation_messages(value):
    """Follow current_node rather than serializing alternate or edited branches."""
    mapping, current = value.get('mapping'), value.get('current_node')
    if isinstance(mapping, dict) and current:
        result, seen = [], set()
        while current:
            if not isinstance(current, str) or current in seen or current not in mapping:
                raise Fault(422, 'native_history_branch_invalid')
            seen.add(current)
            node = mapping[current]
            if not isinstance(node, dict):
                raise Fault(422, 'native_history_branch_invalid')
            if node.get('message'):
                result.append(node['message'])
            current = node.get('parent')
        return list(reversed(result))
    messages = value.get('messages')
    if not isinstance(messages, list):
        raise Fault(422, 'native_history_branch_unavailable')
    return messages
