"""Submission snapshots and fenced reviewer retests."""
from datetime import timedelta

from time import sleep

from django.db import OperationalError, transaction
from django.utils import timezone

from . import reference, services as s
from .models import Audit, Retest, Submission
from .validation import canonical, digest, inspect_package

POLICY = 1
LEASE = timedelta(seconds=90)
VISIBLE = ('pending', 'returned', 'published', 'withdrawn')


def fingerprint(version):
    return {
        'artifact_sha256': version.sha256,
        'content_sha256': digest(canonical(version.content)),
        'case_sha256': digest(canonical(version.content.get('reference_case'))),
    }


def freeze(version, actor, revision, reconstructed=False):
    proof = fingerprint(version)
    check = Audit.objects.filter(version=version, action='checked',
                                 detail__content_sha256=proof['content_sha256'],
                                 detail__artifact_sha256=proof['artifact_sha256']).order_by('-pk').first()
    return Submission.objects.create(
        version=version, actor=actor, revision=revision, content=version.content,
        artifact=bytes(version.artifact), fingerprint=proof, first_check=version.check_report,
        first_check_audit_id=check.pk if check else None, policy=POLICY, reconstructed=reconstructed,
    )


def current_submission(version):
    return version.submissions.defer('artifact').filter(state='pending').first()


def matches(version, snapshot):
    return (snapshot.policy == POLICY and snapshot.fingerprint == fingerprint(version)
            and snapshot.first_check == version.check_report
            and snapshot.fingerprint['content_sha256'] == digest(canonical(snapshot.content)))


def legacy_result(version, snapshot):
    if snapshot and not snapshot.reconstructed:
        return None
    return s.legacy_recheck(version, snapshot.revision if snapshot else version.revision)


def latest_retest(version, snapshot=None):
    return Retest.objects.filter(version=version, submission=snapshot).defer('late_result').order_by('-pk').first()


def effective_status(run):
    if run.status == 'running' and run.expires <= timezone.now():
        return 'interrupted'
    return run.status


def proof_matches(version, run):
    return run.policy == POLICY and run.fingerprint == fingerprint(version) and run.revision == version.revision


def gate(version, snapshot):
    if not s.release_check_matches(version) or (snapshot and not matches(version, snapshot)):
        return {'approve': False, 'status': 'check_required', 'evidence_id': None,
                'message': '当前快照与首检或工件不一致，需退回后重新送审'}
    run = latest_retest(version, snapshot) if snapshot else None
    if run:
        status = effective_status(run) if proof_matches(version, run) else 'stale'
        return {'approve': status == 'passed', 'status': status, 'evidence_id': f'retest:{run.pk}',
                'message': run.result.get('message') or '已发起复测，需在当前轮次取得有效通过结论'}
    legacy = legacy_result(version, snapshot)
    if legacy:
        status = legacy.detail.get('status')
        return {'approve': status == 'passed', 'status': status, 'evidence_id': f'audit:{legacy.pk}',
                'message': legacy.detail.get('message', '已发起复测，需在当前轮次取得有效通过结论')}
    check_id = (snapshot.first_check_audit_id or snapshot.pk) if snapshot else version.revision
    return {'approve': True, 'status': 'first_check', 'evidence_id': f'check:{check_id}',
            'message': '首检与当前送审匹配，可直接批准或按需发起复测'}


def view_run(run, *, late=False):
    status = effective_status(run)
    result = {**run.fingerprint, **run.result, 'status': status,
              'run_id': run.pk, 'submission_id': run.submission_id, 'revision': run.revision,
              'version_id': run.version_id, 'version_revision': run.revision,
              'actor': run.actor.username, 'policy': run.policy, 'started': run.started.isoformat(),
              'expires': run.expires.isoformat(), 'ended': run.ended.isoformat() if run.ended else None}
    if status == 'interrupted' and not run.ended:
        result['message'] = '复测租约已到期，可发起新一次复测'
    if late:
        result['late_result'] = run.late_result
    return result


def archive_run(run, actor, status, message):
    ended = timezone.now()
    if not Retest.objects.filter(pk=run.pk, status='running').update(
            status=status, ended=ended, result={'message': message}):
        return
    run.refresh_from_db()
    s.record(run.version, actor, 'rechecked', view_run(run))


def end_running(version, actor, message):
    running = Retest.objects.filter(version=version, status='running').first()
    if running:
        archive_run(running, actor, 'cancelled', message)


def _get_run(actor, identifier):
    s.require_role(actor, 'reviewers')
    run = Retest.objects.select_related('actor', 'version__item__app').filter(pk=identifier).first()
    if run is None:
        raise s.MarketError('not_found', '复测执行不存在', 404)
    return run


def read_run(actor, identifier):
    return view_run(_get_run(actor, identifier), late=True)


def cancel(actor, identifier, note, key):
    s.require_role(actor, 'reviewers')
    s.text(note, 'reason', True, 4000)

    def action():
        run = _get_run(actor, identifier)
        if run.version.item.app.owner_id == actor.pk:
            raise s.MarketError('self_review', '发布者不能处理自己的复测', 403)
        status = effective_status(run)
        if run.status != 'running':
            raise s.MarketError('state', '复测已结束，请刷新', 409)
        archive_run(run, actor, 'interrupted' if status == 'interrupted' else 'cancelled', note)
        return view_run(run)
    return s.receipted(actor, key, {'action': 'retest_cancel', 'id': identifier, 'note': note}, action)


def recheck(actor, identifier, expected, key, submission_id=None):
    s.require_role(actor, 'reviewers')
    reserved = None

    def reserve():
        nonlocal reserved
        version = s.get_version(actor, identifier, review=True)
        if version.item.app.owner_id == actor.pk:
            raise s.MarketError('self_review', '发布者不能复测自己的版本', 403)
        if type(expected) is not int or version.revision != expected:
            raise s.MarketError('revision_conflict', '版本已更新，请刷新后复测', 409)
        if version.item.kind != 'plugin' or version.state not in ('pending', 'published'):
            raise s.MarketError('state', '只能复测送审或已发布的工具版本', 409)
        snapshot = current_submission(version) if version.state == 'pending' else None
        if submission_id is not None and (type(submission_id) is not int or not snapshot or snapshot.pk != submission_id):
            raise s.MarketError('revision_conflict', '送审轮次已经变化', 409)
        if version.state == 'published':
            s.approved_artifact(version)
        else:
            decision = gate(version, snapshot)
            if decision['status'] == 'check_required':
                raise s.MarketError('check_required', decision['message'], 409)
            if decision['status'] == 'failed':
                raise s.MarketError('retest_failed', '复测用例失败，请退回修改并重新送审', 409)
        latest = latest_retest(version, snapshot)
        if latest and effective_status(latest) == 'running':
            raise s.MarketError('retest_running', '已有复测在执行，请查看执行回执', 409)
        s.update(version, expected)
        if latest and latest.status == 'running':
            archive_run(latest, actor, 'interrupted', '上次复测租约已过期')
        if version.state == 'pending' and snapshot is None:
            snapshot = freeze(version, version.item.app.owner, expected, reconstructed=True)
        reserved = Retest.objects.create(
            version=version, submission=snapshot, actor=actor, revision=version.revision,
            fingerprint=fingerprint(version), policy=POLICY, expires=timezone.now() + LEASE,
        )
        s.record(version, actor, 'retest_started', view_run(reserved))
        return {'run_id': reserved.pk, 'reserved': True}

    ticket = s.receipted(actor, key, {'action': 'recheck', 'id': identifier, 'revision': expected,
                                     **({'submission_id': submission_id} if submission_id is not None else {})}, reserve)
    if not ticket.get('reserved'):
        return ticket  # Existing pre-migration request receipts contained the result itself.
    if reserved is None:
        return view_run(_get_run(actor, ticket['run_id']))
    source = reserved.submission or reserved.version
    try:
        raw = bytes(source.artifact)
        if digest(raw) != reserved.fingerprint['artifact_sha256']:
            raise ValueError('submission artifact integrity mismatch')
        package = inspect_package(raw, reserved.version.number)
        proof = reference.run_reference(package, source.content['reference_case'], allow_aap_receipt=True,
                                        fresh_after=source.updated if reserved.submission is None else source.created)
        result = {'status': proof['status'], 'message': proof['message'], 'environment': proof['environment'],
                  'response': proof.get('result', {}).get('response')}
        if result['status'] not in ('passed', 'failed', 'incomplete'):
            raise ValueError('unknown result')
    except Exception as error:
        result = {'status': 'incomplete', 'message': '复测未能完成：' + type(error).__name__}
    for attempt in range(4):
        try:
            return finish(reserved.pk, result)
        except OperationalError as error:
            if 'locked' not in str(error).lower() or attempt == 3:
                raise
            sleep(0.04 * (attempt + 1))


def finish(identifier, result):
    with transaction.atomic():
        run = Retest.objects.select_related('version__item__app', 'actor').get(pk=identifier)
        version = run.version
        if run.status in ('passed','failed','incomplete'):
            return view_run(run)
        snapshot = current_submission(version) if version.state == 'pending' else None
        now = timezone.now()
        valid = (
            run.status == 'running' and run.expires > now and proof_matches(version, run)
            and version.state in ('pending', 'published') and run.submission_id == (snapshot.pk if snapshot else None)
            and s.release_check_matches(version) and (not snapshot or matches(version, snapshot))
        )
        if valid and Retest.objects.filter(pk=run.pk, status='running', expires__gt=now).update(
                status=result['status'], ended=now, result=result):
            run.refresh_from_db()
            s.record(version, run.actor, 'rechecked', view_run(run))
        else:
            archive_run(run, run.actor, 'interrupted', '复测租约或送审轮次已失效')
            if Retest.objects.filter(pk=run.pk, late_result__isnull=True).update(late_result=result):
                s.record(version, run.actor, 'retest_late', {'run_id': run.pk, 'submission_id': run.submission_id,
                                                            'status': result['status']})
            run.refresh_from_db()
        return view_run(run)


def review_read(actor, identifier, submission_id=None):
    version = s.get_version(actor, identifier)
    owner = version.item.app.owner_id == actor.pk
    if not owner and not s.has_role(actor, 'reviewers'):
        raise s.MarketError('not_found', '版本不存在', 404)
    snapshots = version.submissions.only('id', 'state', 'revision', 'created', 'fingerprint',
                                         'reconstructed').order_by('-pk')
    requested = None
    if submission_id is not None:
        requested = version.submissions.filter(pk=submission_id).first()
        if requested is None:
            raise s.MarketError('not_found', '送审轮次不存在', 404)
    historical = requested
    if version.state not in VISIBLE and not owner and historical is None:
        historical = version.submissions.order_by('-pk').first()
        if historical is None:
            raise s.MarketError('not_found', '版本没有可审阅的送审记录', 404)
    snapshot = historical or (current_submission(version) if version.state == 'pending' else None)
    result = s.version_dict(version)
    if snapshot:
        result.update(content=snapshot.content, check=snapshot.first_check, sha256=snapshot.fingerprint['artifact_sha256'],
                      submission_id=snapshot.pk, policy=snapshot.policy,
                      size=version.size if not historical else len(snapshot.artifact))
    if historical:
        result.update(state=historical.state, review_note=historical.decision_note, historical=True, reviewable=False,
                      download_available=False, check_status='passed')
    elif version.state == 'pending':
        result['approval'] = gate(version, snapshot)
        if version.item.kind == 'role' and s.has_role(actor, 'reviewers'):
            from . import role_contributions
            if role_contributions.record_for(version):
                result['comparison'] = role_contributions.compare(version, snapshot)
    run = latest_retest(version, snapshot)
    result['retest'] = view_run(run) if run else None
    if not historical and version.state == 'published':
        result['fallback'] = s.fallback(version)
        result['risk'] = s.published_risk(version)
    result['submissions'] = [{'id': row.pk, 'state': row.state, 'revision': row.revision,
                              'created': row.created.isoformat(), 'fingerprint': row.fingerprint,
                              'reconstructed': row.reconstructed} for row in snapshots]
    return version, (snapshot if historical or version.state == 'pending' else None), result


def inspect(actor, identifier, submission_id=None):
    version, snapshot, _ = review_read(actor, identifier, submission_id)
    raw = bytes(snapshot.artifact if snapshot else version.artifact)
    expected = snapshot.fingerprint['artifact_sha256'] if snapshot else version.sha256
    if expected and digest(raw) != expected:
        raise s.MarketError('artifact_mismatch', '审核工件与记录摘要不一致', 503)
    return version, raw, expected
