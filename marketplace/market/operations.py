"""Reviewer operations on market versions; production deployment is external."""
from django.core.paginator import Paginator
from django.db.models import Count, Exists, Max, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.db.models.fields.json import KeyTextTransform

from . import reviews, services
from .models import Audit, Feedback, Item, Retest, Submission, Version



def _page(rows, page, projection):
    view = Paginator(rows, 20).get_page(page)
    return {'items': [projection(row) for row in view], 'total': view.paginator.count,
            'page': view.number, 'pages': view.paginator.num_pages}


VISIBLE_STATES = reviews.VISIBLE
CATALOG_KINDS = ('plugin', 'role')
TEST_RESULTS = ('passed', 'failed', 'incomplete', 'running', 'interrupted', 'cancelled')
FEEDBACK_STATES = ('open', 'answered', 'resolved')


def _kind(rows, parameters, field):
    kind = parameters.get('kind')
    if not kind:
        return rows
    if kind not in CATALOG_KINDS:
        raise services.MarketError('validation', '商品类型筛选不正确')
    return rows.filter(**{field: kind})


def _search(parameters):
    return parameters.get('q', '').strip()[:100]


def _visible_versions():
    return Version.objects.filter(Q(state__in=VISIBLE_STATES) | Q(submissions__isnull=False)).distinct()


def _version_rows():
    submitted = Submission.objects.filter(version=OuterRef('pk')).annotate(
        snapshot_name=KeyTextTransform('name', 'content'),
    ).order_by('-pk').values('snapshot_name')[:1]
    return _visible_versions().select_related('item__app__owner').annotate(
        display_name=Coalesce(Subquery(submitted), KeyTextTransform('name', 'content')),
    ).defer('artifact', 'check_report', 'content').order_by('-updated', '-id')


def overview(actor):
    services.require_role(actor, 'reviewers')
    public = _visible_versions().filter(state='published').values('item__kind').annotate(total=Count('item', distinct=True))
    counts = {row['item__kind']: row['total'] for row in public}
    pending = _version_rows().filter(state='pending')
    return {
        'published_plugins': counts.get('plugin', 0),
        'published_roles': counts.get('role', 0),
        'pending_review': pending.count(),
        'open_feedback': Feedback.objects.exclude(state='resolved').count(),
        'exceptional_tests': _test_rows().filter(Q(detail__status__in=('failed','incomplete','interrupted','cancelled')) | Q(run_expired=True)).count(),
        'pending': [_version_result(row) for row in pending.order_by('updated', 'id')[:6]],
        'published_failed': _risk_rows().count(),
        'recent': [_version_result(row) for row in _version_rows()[:6]],
    }


def items(actor, parameters):
    services.require_role(actor, 'reviewers')
    visible_ids = _visible_versions().values('pk')
    visible = Q(versions__pk__in=visible_ids)
    submitted_name = _version_rows().filter(item_id=OuterRef('pk')).values('display_name')[:1]
    rows = Item.objects.select_related('app__owner').prefetch_related('app__translations').annotate(
        display_name=Subquery(submitted_name),
        version_count=Count('versions', filter=visible),
        pending=Count('versions', filter=Q(versions__state='pending')),
        published=Count('versions', filter=Q(versions__state='published')),
        last_update=Max('versions__updated', filter=visible),
    ).filter(Q(version_count__gt=0) | Q(kind='plugin')).order_by('-last_update', 'pk')
    rows = _kind(rows, parameters, 'kind')
    visibility = parameters.get('state')
    if visibility == 'published':
        rows = rows.filter(published__gt=0)
    elif visibility == 'pending':
        rows = rows.filter(pending__gt=0)
    elif visibility:
        raise services.MarketError('validation', '商品状态筛选不正确')
    if search := _search(parameters):
        rows = rows.filter(Q(app__id__icontains=search) |
                           Q(display_name__icontains=search) |
                           Q(display_name__isnull=True, app__translations__name__icontains=search) |
                           Q(app__owner__username__icontains=search) |
                           Q(app__owner__first_name__icontains=search)).distinct()

    def project(row):
        return {
            'id': row.pk, 'name': row.display_name or row.app.safe_translation_getter('name', any_language=True),
            'kind': row.kind,
            'author': row.app.owner.get_full_name() or row.app.owner.username,
            'versions': row.version_count, 'pending': row.pending, 'published': row.published,
            'updated': (row.last_update or row.created).isoformat(),
        }

    return _page(rows, parameters.get('page', 1), project)


def versions(actor, parameters):
    services.require_role(actor, 'reviewers')
    rows = _kind(_version_rows(), parameters, 'item__kind')
    if state := parameters.get('state'):
        if state not in VISIBLE_STATES:
            raise services.MarketError('validation', '版本状态筛选不正确')
        rows = rows.filter(Q(state=state) | Q(state__in=('draft','checking'), submissions__isnull=False)) if state == 'returned' else rows.filter(state=state)
    if parameters.get('risk') == 'failed':
        rows = rows.filter(pk__in=_risk_rows().values('pk'))
    if parameters.get('comparison') == 'suspected':
        from . import role_contributions
        contributed = Audit.objects.filter(action=role_contributions.CONTRIBUTION).values('version_id')
        candidates = rows.filter(state='pending', item__kind='role', pk__in=Subquery(contributed))
        identifiers = [row.pk for row in candidates.iterator()
                       if role_contributions.compare(row, reviews.current_submission(row))['matches']]
        rows = rows.filter(pk__in=identifiers)
    if item := parameters.get('item'):
        rows = rows.filter(item_id=item)
    if search := _search(parameters):
        rows = rows.filter(Q(item__app__id__icontains=search) |
                           Q(item__app__owner__username__icontains=search) |
                           Q(item__app__owner__first_name__icontains=search) |
                           Q(display_name__icontains=search) | Q(number__icontains=search))
    return _page(rows, parameters.get('page', 1), _version_result)


def _version_result(row):
    author = row.item.app.owner
    return {'id': row.pk, 'item_id': row.item_id, 'kind': row.item.kind, 'version': row.number,
            'state': row.state if row.state in VISIBLE_STATES else 'returned', 'check_status': row.check_status if row.state in VISIBLE_STATES else 'passed', 'author': author.get_full_name() or author.username,
            'updated': row.updated.isoformat(), 'content': {'name': row.display_name}}


def _test_result(audit):
    detail = dict(audit.detail)
    if audit.action == 'retest_started' and audit.run_expired:
        detail.update(status='interrupted', message='复测租约已到期，可开启新一次复测')
    if audit.first_from_submission:
        detail['submission_id'] = audit.first_from_submission
    return {'id': audit.pk, 'version_id': audit.version_id,
            'item_id': audit.version.item_id, 'name': audit.display_name,
            'version': audit.version.number, 'action': 'rechecked' if audit.action == 'retest_started' else audit.action,
            'actor': audit.actor.username, 'detail': detail, 'at': audit.at.isoformat()}


def _risk_rows():
    from django.db.models import IntegerField
    from django.db.models.functions import Cast

    failed = Retest.objects.filter(version=OuterRef('pk'), submission__isnull=True, status='failed')
    disposed = Audit.objects.filter(version=OuterRef('pk'), action='continue').annotate(
        disposed_run=Cast(KeyTextTransform('risk_run_id', 'detail'), IntegerField()),
    ).exclude(disposed_run__isnull=True).values('disposed_run')
    return Version.objects.filter(state='published').annotate(
        risk_run=Subquery(failed.order_by('-pk').values('pk')[:1]),
    ).filter(risk_run__isnull=False).exclude(risk_run__in=Subquery(disposed))


def _test_rows():
    evidence = Submission.objects.exclude(first_check_audit_id__isnull=True).values('first_check_audit_id')
    legacy = Q(version__state__in=VISIBLE_STATES, version__submissions__isnull=True)
    still_running = Retest.objects.filter(pk=OuterRef('detail__run_id'), status='running')
    visible = (Q(action='rechecked') | Q(action='retest_started', run_active=True) |
               (Q(action='checked') & (Q(pk__in=evidence) | legacy)))
    return Audit.objects.annotate(run_active=Exists(still_running),
                                  run_expired=Exists(still_running.filter(expires__lte=timezone.now()))).filter(
        visible, version__item__kind='plugin').distinct()


def _record_id(value, label):
    if not value.isascii() or not value.isdecimal() or len(value) > 15 or int(value) < 1:
        raise services.MarketError('validation', label + '不正确')
    return int(value)


def tests(actor, parameters):
    services.require_role(actor, 'reviewers')
    snapshots = Submission.objects.filter(version=OuterRef('version_id')).annotate(
        snapshot_name=KeyTextTransform('name', 'content'),
    ).order_by('-pk').values('snapshot_name')[:1]
    rows = _test_rows().select_related('actor', 'version').annotate(
        display_name=Coalesce(Subquery(snapshots), KeyTextTransform('name', 'version__content')),
        first_from_submission=Subquery(Submission.objects.filter(first_check_audit_id=OuterRef('pk')).values('pk')[:1]),
    ).defer(
        'version__artifact', 'version__check_report', 'version__content',
    ).order_by('-id')
    if identifier := parameters.get('version_id'):
        rows = rows.filter(version_id=_record_id(identifier, '版本 ID'))
    if search := _search(parameters):
        rows = rows.filter(Q(version__item__app__id__icontains=search) |
                           Q(display_name__icontains=search) |
                           Q(version__number__icontains=search) | Q(actor__username__icontains=search))
    if result := parameters.get('result'):
        if result == 'exceptional':
            rows = rows.filter(Q(detail__status__in=('failed', 'incomplete', 'interrupted', 'cancelled')) | Q(run_expired=True))
        elif result == 'running':
            rows = rows.filter(detail__status='running', run_expired=False)
        elif result == 'interrupted':
            rows = rows.filter(Q(detail__status='interrupted') | Q(run_expired=True))
        elif result in TEST_RESULTS:
            rows = rows.filter(detail__status=result)
        else:
            raise services.MarketError('validation', '测试结果筛选不正确')
    if action := parameters.get('source'):
        if action not in ('checked', 'rechecked'):
            raise services.MarketError('validation', '测试来源筛选不正确')
        rows = rows.filter(action__in=('rechecked','retest_started')) if action == 'rechecked' else rows.filter(action=action)
    return _page(rows, parameters.get('page', 1), _test_result)


def _feedback_result(row):
    return {'id': row.pk, 'item_id': row.version.item_id, 'name': row.display_name,
            'version': row.version.number, 'author': row.author.username,
            'description': row.description[:180], 'state': row.state, 'created': row.created.isoformat()}


def feedback(actor, parameters):
    services.require_role(actor, 'reviewers')
    rows = Feedback.objects.select_related('version', 'author').annotate(
        display_name=KeyTextTransform('name', 'version__content'),
    ).defer(
        'version__artifact', 'version__check_report', 'version__content',
    ).order_by('-created', '-id')
    if identifier := parameters.get('feedback_id'):
        row = rows.prefetch_related('replies__author').filter(pk=_record_id(identifier, '反馈 ID')).first()
        if row is None:
            raise services.MarketError('not_found', '反馈不存在', 404)
        options = list(Version.objects.filter(item_id=row.version.item_id, state='published').exclude(
            pk=row.version_id).order_by('-created','-pk').values('id','number')[:100])
        events = Audit.objects.filter(version=row.version, action__startswith='feedback_',
                                      detail__feedback_id=row.pk).select_related('actor').order_by('-pk')[:50]
        return {**_feedback_result(row), **services.feedback_dict(row), 'fix_options': options,
                'events': [{'actor': event.actor.username, 'at': event.at.isoformat(), **event.detail} for event in events]}
    if state := parameters.get('state'):
        if state == 'active':
            rows = rows.exclude(state='resolved')
        elif state in FEEDBACK_STATES:
            rows = rows.filter(state=state)
        else:
            raise services.MarketError('validation', '反馈状态筛选不正确')
    if search := _search(parameters):
        rows = rows.filter(Q(version__item__app__id__icontains=search) |
                           Q(display_name__icontains=search) |
                           Q(author__username__icontains=search) | Q(description__icontains=search))
    return _page(rows, parameters.get('page', 1), _feedback_result)


