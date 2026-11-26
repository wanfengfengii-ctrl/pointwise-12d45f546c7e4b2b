import json
import re
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from html.parser import HTMLParser
from http.cookiejar import CookieJar
from http.server import ThreadingHTTPServer
from threading import Thread
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, build_opener

from desk.http import build_handler, initialize_database


@contextmanager
def running_desk(path):
    initialize_database(path)
    with ThreadingHTTPServer(('127.0.0.1', 0), build_handler(path)) as server:
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}'
        finally:
            server.shutdown()
            thread.join(timeout=5)
            if thread.is_alive():
                raise RuntimeError('环回工作台没有停止')


@dataclass(frozen=True)
class Response:
    status: int
    body: str

    def json(self) -> dict:
        return json.loads(self.body)


class Browser:
    def __init__(self, origin: str):
        self.origin = origin
        self.opener = build_opener(HTTPCookieProcessor(CookieJar()))

    def visit(self, path: str, fields: dict[str, str] | None = None) -> Response:
        payload = urlencode(fields, doseq=True).encode('utf-8') if fields is not None else None
        try:
            response = self.opener.open(self.origin + path, data=payload, timeout=5)
        except HTTPError as error:
            response = error
        with response:
            return Response(response.code, response.read().decode('utf-8'))

    def open_pair(self, round_id: str, old: str, new: str) -> Response:
        return self.visit('/desk?' + urlencode({'round': round_id, 'old': old, 'new': new}))

    def submit(self, form: 'Form', target: str | None = None) -> Response:
        fields = form.fields.copy()
        if target is not None:
            fields['target'] = form.options[target]
        return self.visit(form.action, fields)

    def post_fields(self, action: str, fields: dict) -> Response:
        return self.visit(action, fields)

    def publish(self, round_id: str) -> Response:
        overview = self.visit('/round?' + urlencode({'round': round_id}))
        if overview.status != 200:
            raise AssertionError(f'打开轮次失败：HTTP {overview.status}')
        return self.submit(next(form for form in extract_forms(overview.body) if form.action == '/publish'))


@dataclass
class Form:
    action: str
    source: str | None
    # 同名隐藏字段（勘误批准表单的多值字段）按出现顺序保留为列表。
    fields: dict[str, object] = field(default_factory=dict)
    options: dict[str, str] = field(default_factory=dict)
    checks: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    textareas: dict[str, str] = field(default_factory=dict)

    def hidden(self, name: str):
        value = self.fields.get(name)
        if value is None:
            return []
        return value if isinstance(value, list) else [value]


class _FormParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.forms = []
        self.current = None
        self.textarea_name = None
        self.textarea_parts = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'form' and attrs.get('method', '').lower() == 'post':
            self.current = Form(attrs['action'], attrs.get('data-source'))
            self.forms.append(self.current)
        if self.current is None:
            return
        if tag == 'input' and attrs.get('type') == 'hidden':
            name, value = attrs['name'], attrs['value']
            existing = self.current.fields.get(name)
            if existing is None:
                self.current.fields[name] = value
            elif isinstance(existing, list):
                existing.append(value)
            else:
                self.current.fields[name] = [existing, value]
        if tag == 'input' and attrs.get('type') == 'checkbox':
            if 'disabled' not in attrs:
                self.current.checks[attrs['name']].append(attrs['value'])
        if tag == 'option' and 'data-cue' in attrs and 'disabled' not in attrs:
            self.current.options[attrs['data-cue']] = attrs['value']
        if tag == 'textarea':
            self.textarea_name = attrs.get('name')
            self.textarea_parts = []

    def handle_data(self, data):
        if self.textarea_name is not None:
            self.textarea_parts.append(data)

    def handle_endtag(self, tag):
        if tag == 'textarea' and self.current is not None and self.textarea_name is not None:
            self.current.textareas[self.textarea_name] = ''.join(self.textarea_parts)
            self.textarea_name = None
            self.textarea_parts = []
        if tag == 'form':
            self.current = None


def extract_forms(body: str) -> list[Form]:
    parser = _FormParser()
    parser.feed(body)
    parser.close()
    return parser.forms


def choice_form(body: str, source: str) -> Form:
    return next(form for form in extract_forms(body) if form.action == '/confirm' and form.source == source)


def correction_form(body: str) -> Form:
    """勘误预览表单：fields 为隐藏字段，checks 为可勾选的待撤/必保候选。"""
    return next(form for form in extract_forms(body) if form.action == '/correction/preview')


def approval_form(body: str) -> Form:
    return next(form for form in extract_forms(body) if form.action == '/correction/approve')


def proof_number(response: Response) -> int:
    match = re.search(r'data-proof="([0-9]+)"', response.body)
    if response.status != 201 or match is None:
        raise AssertionError(f'没有实际发行号：HTTP {response.status}')
    return int(match.group(1))
