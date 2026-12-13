"""Account-owned copies of approved artifacts for isolated SDK trials."""
from django.db import transaction
from django.db.models.fields.json import KeyTextTransform
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
import platform

from . import reference, services
from .models import TrialInstallation
from .validation import canonical, digest, inspect_package


def trial_package(raw, version):
    package = inspect_package(raw, version.number)
    manifest = package['manifest']
    hosting = manifest['hosting']
    python_version = platform.python_version()
    dependencies = [Requirement(value) for value in package['project'].get('dependencies', [])]
    interfaces = hosting.get('public_interfaces', {})
    unsupported = (
        manifest['plugin_type'] != version.item_id
        or hosting.get('dependencies')
        or hosting.get('required_permissions')
        or not isinstance(interfaces, dict)
        or interfaces.get('consumes')
        or manifest.get('config_schema')
        or any(dep.name.lower().replace('_', '-') != 'dsh-plugin-sdk'
               or dep.url or dep.extras or '1.0.0' not in dep.specifier for dep in dependencies
               if dep.marker is None or dep.marker.evaluate())
        or python_version not in SpecifierSet(package['project']['requires-python'])
    )
    if unsupported:
        raise services.MarketError('host_required', '该版本需要独立 AAP 宿主、配置或此环境未供给的依赖', 409)
    return package


def receipt(row, show_case=False, name=None):
    version = row.version
    result = {
        'id': row.pk, 'version_id': version.pk, 'item_id': version.item_id,
        'version': version.number, 'name': version.content['name'] if name is None else name, 'sha256': row.sha256,
        'environment': row.environment, 'installed_at': row.created.isoformat(),
        'state': 'ready' if version.state == 'published' else 'withdrawn',
    }
    if show_case:
        services.approved_artifact(version)
        result['example_input'] = version.content['reference_case']['input']
    return result


def install(actor, identifier, sha256):
    services.require_user(actor)
    version = services.public_version(identifier)
    raw = services.approved_artifact(version)
    if version.item.kind != 'plugin':
        raise services.MarketError('validation', '机器人角色请使用复制或下载配置')
    if sha256 != version.sha256:
        raise services.MarketError('artifact_changed', '商品版本摘要不一致，请刷新详情后重试', 409)
    if (version.content.get('reference_case') or {}).get('method') == 'config_only':
        raise services.MarketError('trial_unavailable', '请在兼容的 AAP 验证配置生效和停用回退', 409)
    previous = TrialInstallation.objects.filter(owner=actor, version=version).first()
    if previous and previous.sha256 == sha256 and digest(bytes(previous.artifact)) == sha256:
        return receipt(previous, show_case=True)
    package = trial_package(raw, version)
    proof = reference.run_reference(package, version.content.get('reference_case'))
    if proof['status'] != 'passed':
        raise services.MarketError(
            'trial_unavailable', proof['message'], 503 if proof['status'] == 'incomplete' else 409,
        )
    with transaction.atomic():
        current = services.public_version(identifier)
        if services.approved_artifact(current) != raw:
            raise services.MarketError('artifact_changed', '安装期间发行工件发生变化', 409)
        row, _ = TrialInstallation.objects.update_or_create(
            owner=actor, version=current,
            defaults={'sha256': sha256, 'artifact': raw, 'environment': proof['environment']},
        )
    return receipt(row, show_case=True)


def installations(actor):
    services.require_user(actor)
    rows = TrialInstallation.objects.filter(owner=actor).select_related('version').annotate(
        trial_name=KeyTextTransform('name', 'version__content'),
    ).defer('artifact', 'version__artifact', 'version__check_report', 'version__content').order_by('-created', '-id')[:100]
    return [receipt(row, name=row.trial_name or '') for row in rows]


def get(actor, identifier):
    services.require_user(actor)
    row = TrialInstallation.objects.filter(pk=identifier, owner=actor).select_related('version').first()
    if row is None:
        raise services.MarketError('not_found', '试用安装不存在', 404)
    return row


def invoke(actor, identifier, payload):
    if not isinstance(payload, dict) or len(canonical(payload)) > 32768:
        raise services.MarketError('validation', '请输入 32 KiB 以内的 JSON 对象')
    row = get(actor, identifier)
    services.approved_artifact(row.version)
    raw = bytes(row.artifact)
    if row.sha256 != row.version.sha256 or digest(raw) != row.sha256:
        raise services.MarketError('artifact_mismatch', '试用工件摘要不一致', 503)
    package = trial_package(raw, row.version)
    case = {**row.version.content['reference_case'], 'input': payload}
    proof = reference.run_reference(package, case, compare_expected=False)
    current = services.public_version(row.version_id)
    try:
        if services.approved_artifact(current) != raw:
            raise services.MarketError('artifact_mismatch', '试用期间发行工件发生变化', 503)
    except services.MarketError as error:
        services.record(current, actor, 'trial_discarded', {'installation_id': row.pk, 'reason': error.code})
        raise
    return {'status': proof['status'], 'message': proof['message'], 'sha256': row.sha256,
            'environment': proof['environment'], 'response': proof.get('result', {}).get('response')}
