"""Pure calendar selection; never changes immutable backup manifests."""
from datetime import datetime
from zoneinfo import ZoneInfo

CALENDAR_ZONE = ZoneInfo('Asia/Shanghai')


def retention_labels(points, policy):
    ordered = sorted((p for p in points if not p.get('protected')
                      and p.get('verified', True) and p.get('business_complete', True)),
                     key=lambda p: (p['created_at'], p['id']), reverse=True)
    labels = {}
    for point in ordered[:policy['keep_count']]:
        labels.setdefault(point['id'], []).append('recent')
    for kind in ('daily', 'weekly', 'monthly'):
        count = policy.get('keep_' + kind, 0)
        seen = set()
        for point in ordered:
            if len(seen) >= count:
                break
            day = datetime.fromtimestamp(point['created_at'], CALENDAR_ZONE)
            iso = day.isocalendar()
            bucket = {'daily': (day.year, day.month, day.day),
                      'weekly': (iso.year, iso.week), 'monthly': (day.year, day.month)}[kind]
            if bucket not in seen:
                seen.add(bucket)
                labels.setdefault(point['id'], []).append(kind)
    return labels


def scoped_points(points, policy, subject):
    # Unbound legacy/old-scope points stay outside automated deletion.
    return [p for p in points if p.get('policy_id') == policy['id']
            and p.get('target_id') == policy['target_id']
            and p.get('data_subject') == subject]
