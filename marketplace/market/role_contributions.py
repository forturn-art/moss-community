"""AAP robot publication intake, restricted to verified APP-bound owners."""

import hashlib
import hmac
import json
import re
import time
import unicodedata

from django.contrib.auth.models import User
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from . import federation, services as s
from .models import Audit, Version
from .validation import canonical, digest, validate_content


CONTRIBUTION = 'role_contribution'
MAC_DOMAIN = b'app-market-robot-v1\0'
COMPARISON_ALGORITHM = 'role-trigrams-v1'
PROJECTION_FIELDS = {'name', 'role', 'instructions'}


def content(profile):
    if not isinstance(profile, dict) or set(profile) != PROJECTION_FIELDS:
        raise s.MarketError('invalid_role_projection', '只接受主站机器人公开配置。')
    role = s.text(profile['role'], 'responsibility', True, 500).strip()
    name = s.text(profile['name'], 'name', True, 40).strip()
    instructions = s.text(profile['instructions'], 'instructions', True, 12000).strip()
    return validate_content({
        'summary': role, 'description': role, 'industries': ['通用'], 'purpose': '办公工具',
        'license': 'AGPL-3.0-or-later', 'changes': '由机器人所有者在主站投稿',
        'compatibility': '数字员工主站机器人角色配置', 'icon': 'tool',
        'role': {'name': name, 'avatar': 'flow', 'identity': role,
                 'responsibility': role, 'instructions': instructions,
                 'personality': '遵循工作说明',
                 'greeting': '请告诉我你希望完成的工作。'},
    }, 'role', True)


def record_for(version):
    return Audit.objects.filter(version=version, action=CONTRIBUTION).order_by('-pk').first()


def normalize(value):
    return re.sub(r'[^\w]', '', unicodedata.normalize('NFKC', value).casefold())


def role_values(role):
    return [
        normalize(role.get('responsibility', '')),
        normalize(role.get('instructions', '')),
        sorted({(skill['id'], skill.get('version', '')) for skill in role.get('skills', [])}),
    ]


def trigrams(value):
    return {value[i:i + 3] for i in range(max(1, len(value) - 2))} if value else set()


def similarity(left, right):
    left, right = trigrams(left), trigrams(right)
    return len(left & right) / len(left | right) if left or right else 0


def compare(version, snapshot=None):
    role = (snapshot.content if snapshot else version.content)['role']
    values = role_values(role)
    matches = []
    rows = Version.objects.filter(item__kind='role', state__in=['published', 'pending']).exclude(
        pk=version.pk).exclude(item_id=version.item_id).only('id', 'item_id', 'state', 'content')
    for row in rows.iterator():
        candidate = row.content['role']
        other = role_values(candidate)
        exact = values == other
        score = round(.35 * similarity(values[0], other[0]) + .65 * similarity(values[1], other[1]), 3)
        if not exact and score < .5:
            continue
        matches.append({'id': row.pk, 'item_id': row.item_id, 'state': row.state,
                        'kind': 'exact' if exact else 'similar', 'score': 1 if exact else score,
                        'name': candidate['name'], 'responsibility': candidate['responsibility'],
                        'instructions': candidate['instructions'][:1200]})
    matches.sort(key=lambda row: (-row['score'], row['state'] != 'published', row['id']))
    previous = Version.objects.filter(item_id=version.item_id, state='published').exclude(
        pk=version.pk).order_by('-pk').first()
    changes = {}
    if previous:
        for field in ('name', 'responsibility', 'instructions'):
            old, new = previous.content['role'][field], role[field]
            if old != new:
                changes[field] = {'before': old[:1200], 'after': new[:1200]}
    proof = {'algorithm': COMPARISON_ALGORITHM, 'candidate': digest(canonical(role)),
             'matches': matches, 'previous_id': previous.pk if previous else None}
    return {**proof, 'id': digest(canonical(proof)), 'matches': matches[:5], 'changes': changes,
            'exact_published': any(row['kind'] == 'exact' and row['state'] == 'published' for row in matches)}


def receipt(version):
    return {'id': version.pk, 'item_id': version.item_id, 'version': version.number,
            'state': version.state, 'review_note': version.review_note}


def mutate(actor, payload):
    identity = [payload['tenant'], payload['account'], payload['bot']]
    item_id = 'bot-role-' + digest(canonical(identity))[:36]
    rows = Version.objects.filter(item_id=item_id, item__app__owner=actor).order_by('-pk')
    if payload['action'] == 'status':
        current = rows.first()
        return receipt(current) if current else None
    cleaned = content(payload['profile'])

    def action():
        current = rows.first()
        if current and current.state == 'pending':
            return receipt(current)
        if current and current.state == 'published' and current.content == cleaned:
            return receipt(current)
        if current and current.state in {'returned', 'draft'}:
            s.update(current, current.revision, content=cleaned, state='draft',
                     check_status='not_checked', check_report={}, review_note='')
        else:
            number = f'1.0.{rows.count()}'
            data = s.create_version(actor, {'id': item_id, 'version': number, 'kind': 'role',
                                            'content': cleaned}, 'create-' + payload['request_id'],
                                    contribution=True)
            current = rows.get(pk=data['id'])
        s.record(current, actor, CONTRIBUTION)
        checked = s.check_version(actor, current.pk, current.revision, contribution=True)
        result = s.submit_version(actor, current.pk, checked['revision'], 'review-' + payload['request_id'],
                                  contribution=True)
        return {key: result[key] for key in ('id', 'item_id', 'version', 'state', 'review_note')}

    return s.receipted(actor, 'app-' + payload['request_id'],
                       {'action': 'contribute', 'item_id': item_id, 'content': cleaned}, action)


def _signed_payload(request):
    if request.content_type != 'application/json' or len(request.body) > 64000:
        raise s.MarketError('invalid_role_projection', '机器人配置格式或大小不正确。', 400)
    payload = json.loads(request.body)
    if not isinstance(payload, dict):
        raise s.MarketError('invalid_role_projection', '机器人配置格式不正确。')
    config = federation.client().config()
    expected = hmac.new(config['client_secret'].encode(), MAC_DOMAIN + canonical(payload),
                        hashlib.sha256).hexdigest()
    signature = request.headers.get('X-App-Market-Signature', '')
    if not re.fullmatch(r'[a-f0-9]{64}', signature) or not hmac.compare_digest(signature, expected):
        raise s.MarketError('untrusted_app', '无法核实投稿来源。', 403)
    fields = {'issuer', 'subject', 'account', 'tenant', 'issued_at', 'action', 'bot', 'request_id'}
    action = payload.get('action')
    if action == 'submit':
        fields.add('profile')
    if (set(payload) != fields or action not in ('submit', 'status')
            or payload['issuer'] != config['issuer'] or type(payload['issued_at']) is not int
            or abs(time.time() - payload['issued_at']) > 90
            or any(not isinstance(payload[k], str) or not 1 <= len(payload[k]) <= 180
                   for k in ('subject', 'account', 'tenant', 'bot'))
            or not isinstance(payload['request_id'], str)
            or not re.fullmatch(r'[A-Za-z0-9_.:-]{8,72}', payload['request_id'])):
        raise s.MarketError('invalid_role_handoff', '投稿信息已失效，请从主站重试。', 403)
    subject = payload['subject']
    if not re.fullmatch(r'[1-9][0-9]{0,17}', subject):
        raise s.MarketError('market_account_unavailable', '未绑定可用的市场身份。', 403)
    actor = User.objects.filter(pk=int(subject), is_active=True).first()
    if actor is None:
        raise s.MarketError('market_account_unavailable', '未绑定可用的市场身份。', 403)
    return actor, payload


@csrf_exempt  # Server-to-server only. The connection cannot use a browser account cookie.
@require_POST
def handoff(request):
    try:
        actor, payload = _signed_payload(request)
        result = mutate(actor, payload)
    except ValueError as error:
        return JsonResponse({'ok': False, 'error': str(error)}, status=400)
    except federation.FederationError:
        return JsonResponse({'ok': False, 'error': '市场身份接入暂不可用。'}, status=503)
    except s.MarketError as error:
        return JsonResponse({'ok': False, 'error': error.message, 'code': error.code}, status=error.status)
    return JsonResponse({'ok': True, 'result': result}, headers={'Cache-Control': 'no-store'})
