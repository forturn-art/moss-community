"""Authoritative market state transitions and permission checks."""
import re
from django.contrib.auth.models import User
from django.db import transaction,IntegrityError
from django.utils import timezone
from nextcloudappstore.core.models import App,AppRelease,AppAuthor,License
from .models import Item,Version,Audit,RequestReceipt,PrivateDraft,Feedback,Reply,Vocabulary
from .validation import canonical,digest,text,validate_content,validate_role,inspect_package,ValidationError

class MarketError(Exception):
    def __init__(self,code,message,status=400,fields=None):self.code=code;self.message=message;self.status=status;self.fields=fields or {}

def require_user(actor):
    if not actor.is_authenticated:raise MarketError('unauthorized','请先登录市场账号',401)
    if not User.objects.filter(pk=actor.pk,is_active=True).exists():raise MarketError('unauthorized','账号已停用',401)

def has_role(actor,role):
    if not actor.is_authenticated:
        return False
    if hasattr(actor, 'market_delegated_roles'):
        action = {'publishers':'market:publish','reviewers':'market:review'}.get(role)
        if action not in actor.market_delegated_roles:
            return False
    return User.objects.filter(pk=actor.pk, is_active=True, groups__name='market_'+role).exists()

def require_role(actor,role):
    require_user(actor)
    if not has_role(actor,role):raise MarketError('forbidden','当前账号没有此市场操作权限',403)

def get_version(actor,identifier,owner=False,review=False):
    require_user(actor)
    try:v=Version.objects.select_related('item__app__owner','upstream_release').get(pk=identifier)
    except (Version.DoesNotExist,ValueError):raise MarketError('not_found','版本不存在',404) from None
    if owner and v.item.app.owner_id!=actor.id:raise MarketError('not_found','版本不存在',404)
    if review:require_role(actor,'reviewers')
    return v

def public_version(identifier, *, tenant=None):
    if type(identifier) is not int:raise MarketError('validation','版本ID必须是正整数')
    if identifier<1:raise MarketError('not_found','公开版本不存在',404)
    try:v=Version.objects.select_related('item__app__owner').get(pk=identifier,state__in=['published','withdrawn'])
    except (Version.DoesNotExist,ValueError):raise MarketError('not_found','公开版本不存在',404) from None
    from . import audience
    if not audience.includes(v.item, tenant):
        raise MarketError('not_found','公开版本不存在',404)
    return v

def update(v,expected,**values):
    if type(expected) is not int or expected!=v.revision:raise MarketError('revision_conflict','内容已被其他操作更新，请读取最新版本后重试',409)
    if not Version.objects.filter(pk=v.pk,revision=expected).update(**values,revision=expected+1,updated=timezone.now()):raise MarketError('revision_conflict','并发修改冲突，请先刷新',409)
    v.refresh_from_db()
    return v

def record(v,actor,action,detail=None):Audit.objects.create(version=v,actor=actor,action=action,detail=detail or {})

def receipted(actor,key,payload,action):
    require_user(actor)
    if not isinstance(key,str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{8,100}',key):raise MarketError('request_id','需要8—100位请求标识')
    fingerprint=digest(canonical(payload))
    with transaction.atomic():
        row=RequestReceipt.objects.filter(owner=actor,key=key).first()
        if row:
            if row.digest!=fingerprint:raise MarketError('request_conflict','相同请求标识不能用于不同内容',409)
            return row.result
        result=action()
        RequestReceipt.objects.create(owner=actor,key=key,digest=fingerprint,result=result)
        return result

def version_dict(v,full=True):
    c=v.content
    out={'id':v.id,'item_id':v.item_id,'kind':v.item.kind,'version':v.number,'revision':v.revision,'state':v.state,'sha256':v.sha256,'size':v.size,'check_status':v.check_status,'author':v.item.app.owner.get_full_name() or v.item.app.owner.username,'author_username':v.item.app.owner.username,'created':v.created.isoformat(),'updated':v.updated.isoformat(),'download_available':v.state=='published','schema_version':1,'origin':v.origin}
    out['publisher_id'] = str(v.item.app.owner_id)
    if full:out.update(content=c,check=v.check_report,review_note=v.review_note,reviewer=v.reviewer.username if v.reviewer_id else None)
    else:
        out['content']={k:c.get(k) for k in ['name','summary','industries','purpose','icon','compatibility','permissions']}
        if v.item.kind=='role':out['role']={k:c.get('role',{}).get(k) for k in ['name','avatar','identity','tags','responsibility']}
    return out

def export_role(v):
    return {'schema':'dsh-robot-configuration','schema_version':1,'source':{'item_id':v.item_id,'version':v.number,'sha256':digest(canonical(v.content))},'configuration':v.content['role'],'execution':{'schedules_enabled':False,'automatic_execution_enabled':False,'channels_enabled':False},'requires_local_binding':['tools','model','materials'],'model_trial':'未进行真实模型试用'}

def bindings(v, role=None):
    role = v.content.get('role', {}) if role is None else role
    pending=[]
    for s in role.get('skills',[]):
        available=Version.objects.filter(item_id=s['id'],item__kind='plugin',state='published').exists()
        pending.append({**s,'available_in_market':available,'reason':'在主站重新绑定工具和权限' if available else '市场未找到已发布技能；需补齐或在主站重新绑定'})
    return {'pending':pending,'installed':False,'permissions_granted':False}

def create_version(actor,payload,key,*,contribution=False):
    if not contribution:
        require_role(actor,'publishers')
        if str(payload.get('id')).startswith('bot-role-'):
            raise MarketError('forbidden','此类角色须从本人机器人投稿。',403)
    elif payload.get('kind') != 'role' or not str(payload.get('id')).startswith('bot-role-'):
        raise MarketError('forbidden','主站投稿只接受机器人角色。',403)
    slug=payload.get('id','');kind=payload.get('kind');number=payload.get('version','')
    if not isinstance(slug,str) or not re.fullmatch(r'[a-z0-9][a-z0-9_.-]{1,99}',slug):raise MarketError('validation','商品ID需为2—100位小写字母、数字、点或短横线',fields={'id':'稳定ID格式错误'})
    if not isinstance(kind,str) or kind not in {'plugin','role'}:raise MarketError('validation','请选择工具或角色',fields={'kind':'类型必须是plugin或role字符串'})
    if not isinstance(number,str) or not re.fullmatch(r'\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?',number):raise MarketError('validation','版本使用如1.0.0的语义版本',fields={'version':'版本格式错误'})
    content=validate_content(payload.get('content',{}),kind,False)
    def action():
        existing=Item.objects.select_related('app').filter(pk=slug).first()
        if existing and existing.app.owner_id!=actor.id:raise MarketError('not_found','商品ID不可用',404)
        if existing and existing.kind!=kind:raise MarketError('kind_conflict','同一商品不能改变类型',409)
        if Version.objects.filter(item_id=slug,number=number).exists():raise MarketError('version_exists','该版本已存在，请继续原草稿或创建新版本',409)
        if not existing:
            app=App.objects.create(id=slug,owner=actor,name=content['name'],summary=content['summary'],description=content['description'])
            author,_=AppAuthor.objects.get_or_create(name=actor.get_full_name() or actor.username);app.authors.add(author)
            existing=Item.objects.create(app=app,kind=kind)
        v=Version.objects.create(item=existing,number=number,content=content)
        record(v,actor,'created');return version_dict(v)
    return receipted(actor,key,{'action':'create','payload':payload},action)

def save_version(actor,identifier,expected,content):
    require_role(actor,'publishers')
    with transaction.atomic():
        v=get_version(actor,identifier,owner=True)
        if v.revision!=expected:raise MarketError('revision_conflict','草稿有新修改，请先刷新',409)
        if v.state not in {'draft','returned'}:raise MarketError('immutable','已提交/发布版本不可直接修改，退回后编辑或创建新版本',409)
        clean=validate_content(content,v.item.kind,False)
        update(v,expected,content=clean,state='draft',check_status='not_checked',check_report={},reviewer=None)
        record(v,actor,'saved');return version_dict(v)

def upload_package(actor,identifier,expected,raw):
    require_role(actor,'publishers')
    if len(raw)>20*1024*1024:raise MarketError('too_large','包超过20MiB上限',413)
    with transaction.atomic():
        v=get_version(actor,identifier,owner=True)
        if v.item.kind!='plugin' or v.state not in {'draft','returned'}:raise MarketError('immutable','仅工具草稿可上传包',409)
        update(v,expected,artifact=raw,sha256=digest(raw),size=len(raw),state='draft',check_status='not_checked',check_report={},reviewer=None)
        record(v,actor,'uploaded',{'sha256':v.sha256,'size':v.size});return version_dict(v)

def check_version(actor,identifier,expected,*,contribution=False):
    if not contribution:
        require_role(actor,'publishers')
    with transaction.atomic():
        v=get_version(actor,identifier,owner=True)
        if contribution:
            from . import role_contributions
            if v.item.kind != 'role' or not role_contributions.record_for(v):
                raise MarketError('forbidden','主站投稿只接受本人角色。',403)
        from datetime import timedelta
        stale_check=v.state=='checking' and v.updated<timezone.now()-timedelta(seconds=30)
        if v.state not in {'draft','returned'} and not stale_check:raise MarketError('state','检查仍在执行或当前状态不能检查；中断检查30秒后可重试',409)
        update(v,expected,state='checking',check_status='checking',check_report={})
        captured_revision=v.revision;content_hash=digest(canonical(v.content));raw=bytes(v.artifact)
    report={'content_sha256':content_hash,'artifact_sha256':digest(raw),'at':timezone.now().isoformat()}
    status='passed'
    try:
        clean=validate_content(v.content,v.item.kind,True)
        if v.item.kind=='role':
            report.update(message='完整配置与复制边界检查通过；未进行真实模型试用',fields=list(clean['role']),model_trial='未测试',bindings=bindings(v))
            if contribution:
                comparison = role_contributions.compare(v)
                report['comparison'] = {key: comparison[key] for key in ('algorithm', 'candidate', 'id')}
            raw=canonical(export_role(v))
            report['artifact_sha256']=digest(raw)
        else:
            if not raw:raise ValidationError('请先上传tar.gz插件包',{'package':'缺少插件包'})
            package=inspect_package(raw,v.number)
            if package['manifest']['plugin_type']!=v.item_id:raise ValidationError('plugin.json.plugin_type 必须与商品稳定ID一致',{'package':'插件ID不一致'})
            from .reference import run_reference
            reference=run_reference(package,v.content.get('reference_case'),allow_aap_receipt=True)
            report.update(message=reference['message'],reference=reference,manifest=package['manifest'],project=package['project'],signature=package['signature'])
            status=reference['status']
    except ValidationError as e:status='failed';report.update(message=str(e),fields=e.fields)
    except Exception as e:status='incomplete';report.update(message='检查未能完成：'+type(e).__name__)
    with transaction.atomic():
        v=get_version(actor,identifier,owner=True)
        if v.state!='checking' or v.revision!=captured_revision:raise MarketError('revision_conflict','检查期间版本发生变化，结果未应用',409)
        values={'state':'draft','check_status':status,'check_report':report}
        if v.item.kind=='role' and status=='passed':values.update(artifact=raw,sha256=digest(raw),size=len(raw))
        update(v,captured_revision,**values)
        evidence = {key: report[key] for key in ('content_sha256', 'artifact_sha256', 'message')}
        evidence['status'] = status
        reference = report.get('reference', {})
        if reference:
            evidence.update(environment=reference['environment'],
                            case_sha256=digest(canonical(v.content.get('reference_case'))),
                            response=reference.get('result', {}).get('response'))
        record(v,actor,'checked',evidence)
        return version_dict(v)

def release_check_matches(version):
    if version.check_status != 'passed':
        return False
    report = version.check_report
    return (
        report.get('content_sha256') == digest(canonical(version.content))
        and report.get('artifact_sha256') == version.sha256
        and version.sha256 == digest(bytes(version.artifact))
    )

def legacy_recheck(version, revision=None):
    return Audit.objects.filter(
        version=version, action='rechecked',
        detail__revision=version.revision if revision is None else revision,
        detail__artifact_sha256=version.sha256,
        detail__content_sha256=digest(canonical(version.content)),
        detail__case_sha256=digest(canonical(version.content.get('reference_case'))),
    ).order_by('-pk').first()


def approved_artifact(version):
    if version.state != 'published':
        raise MarketError('withdrawn', '该版本已撤回，不再分发', 410)
    data = bytes(version.artifact)
    if (version.upstream_release is None or version.upstream_release.signature != version.sha256
            or not release_check_matches(version)):
        raise MarketError('artifact_mismatch', '工件与批准版本的摘要不一致，暂停分发', 503)
    from . import reviews
    snapshot = version.submissions.defer('artifact').filter(state='published').first()
    if snapshot and not reviews.matches(version, snapshot):
        raise MarketError('artifact_mismatch', '内容与已批准快照不一致，暂停分发', 503)
    return data


def submit_version(actor, identifier, expected, key, check_id=None, *, contribution=False):
    from . import reviews
    if not contribution:
        require_role(actor, 'publishers')

    def action():
        v = get_version(actor, identifier, owner=True)
        if contribution:
            from . import role_contributions
            if v.item.kind != 'role' or not role_contributions.record_for(v):
                raise MarketError('forbidden','主站投稿只接受本人角色。',403)
        if v.state != 'draft' or not release_check_matches(v):
            raise MarketError('check_required', '请先完成当前内容及工件的检查', 409)
        if check_id is not None and check_id != v.check_report.get('at'):
            raise MarketError('revision_conflict', '首检回执已变化，请刷新', 409)
        update(v, expected, state='pending')
        snapshot = reviews.freeze(v, actor, v.revision)
        record(v, actor, 'submitted', {'submission_id': snapshot.pk, **snapshot.fingerprint})
        return {**version_dict(v), 'submission_id': snapshot.pk, 'fingerprint': snapshot.fingerprint}
    return receipted(actor, key, {'action':'submit','id':identifier,'revision':expected,
                                 **({'check_id': check_id} if check_id is not None else {})}, action)


def fallback(version):
    rows = Version.objects.filter(item_id=version.item_id, state='published').exclude(pk=version.pk).select_related(
        'upstream_release').order_by('-created', '-pk')
    for row in rows:
        try:
            approved_artifact(row)
        except MarketError:
            continue
        return {'id': row.pk, 'version': row.number}
    return None


_UNSET = object()


def review_version(actor, identifier, expected, decision, note, key, *,
                   submission_id=None, evidence_id=None, fallback_id=_UNSET,
                   comparison_id=None, duplicate_reason=''):
    from . import reviews
    require_role(actor, 'reviewers')
    text(note, 'review_note', True, 4000)
    if not isinstance(decision, str) or decision not in {'approve', 'return', 'withdraw', 'continue'}:
        raise MarketError('validation','审核操作不正确')

    def action():
        v = get_version(actor, identifier, review=True)
        if v.item.app.owner_id == actor.id:
            raise MarketError('self_review','发布者不能审核自己的发布',403)
        if type(expected) is not int or expected != v.revision:
            raise MarketError('revision_conflict', '版本已更新，请查看当前证据后重试', 409)
        was_public = decision in {'withdraw', 'continue'}
        if v.state != ('published' if was_public else 'pending'):
            raise MarketError('state','此版本状态已变化，当前操作不可用',409)
        snapshot = None if was_public else reviews.current_submission(v)
        if submission_id is not None and (type(submission_id) is not int or not snapshot or snapshot.pk != submission_id):
            raise MarketError('revision_conflict','送审轮次已变化',409)
        evidence = reviews.gate(v, snapshot) if decision in {'approve', 'return'} else None
        if evidence_id is not None and decision == 'approve' and evidence_id != evidence['evidence_id']:
            raise MarketError('revision_conflict','审核证据已更新，请重新核对',409)
        if decision == 'approve' and snapshot and digest(bytes(snapshot.artifact)) != snapshot.fingerprint['artifact_sha256']:
            raise MarketError('check_required', '送审工件与固定文件已不一致，需退回后重新送审', 409)
        if decision == 'approve' and not evidence['approve']:
            code = 'check_required' if evidence['status'] == 'check_required' else 'retest_required'
            raise MarketError(code, evidence['message'], 409)
        comparison = None
        if decision == 'approve' and v.item.kind == 'role':
            from . import role_contributions
            if role_contributions.record_for(v):
                comparison = role_contributions.compare(v, snapshot)
                text(duplicate_reason, 'duplicate_reason', False, 2000)
                if comparison_id != comparison['id']:
                    raise MarketError('comparison_changed','查重结果已更新，请重新查看。',409)
                if comparison['exact_published']:
                    raise MarketError('duplicate_role','已有完全相同的公开角色，请退回投稿。',409)
                if comparison['matches']:
                    text(duplicate_reason, 'duplicate_reason', True, 2000)
        next_version = fallback(v) if decision == 'withdraw' else None
        if decision == 'withdraw' and fallback_id is not _UNSET and fallback_id != (next_version or {}).get('id'):
            raise MarketError('revision_conflict', '撤回后的回落版本已变化，请刷新后确认', 409)
        if decision == 'continue':
            approved_artifact(v)
            risk = published_risk(v)
            if not risk or evidence_id != risk['evidence_id']:
                raise MarketError('revision_conflict', '待处置的复测证据已变化', 409)
            evidence = risk
        if not was_public and snapshot is None and release_check_matches(v):
            snapshot = reviews.freeze(v, v.item.app.owner, v.revision, reconstructed=True)
        before = v.state
        target = {'withdraw': 'withdrawn', 'approve': 'published', 'return': 'returned', 'continue': 'published'}[decision]
        origin = v.origin
        if decision == 'approve':
            if v.item.customer_access == []:
                raise MarketError('audience_required', '请先为专享插件指定客户', 409)
            app = v.item.app
            c = snapshot.content
            app.name = c['name'];app.summary = c['summary'];app.description = c['description']
            app.last_release = timezone.now();app.save()
            release = AppRelease.objects.create(
                app=app, version=v.number, platform_version_spec=c['compatibility'],
                raw_platform_version_spec=c['compatibility'], php_version_spec='*', raw_php_version_spec='*',
                signature=v.sha256, signature_digest='sha256', download=f'/api/v1/versions/{v.id}/download',
                changelog=c['changes'],
            )
            license_row, _ = License.objects.get_or_create(id=c['license'], defaults={'name':c['license']})
            release.licenses.add(license_row)
            v.upstream_release = release
            origin = 'original' if has_role(v.item.app.owner, 'original_publishers') else 'author'
        update(v, expected, state=target, reviewer=actor, review_note=note, upstream_release=v.upstream_release, origin=origin)
        if snapshot:
            snapshot.state = target
            snapshot.decision_note = note
            snapshot.save(update_fields=['state','decision_note'])
        if decision in {'return', 'withdraw'}:
            reviews.end_running(v, actor, '版本已退回或撤回，停止使用本次复测')
        detail = {'reason': note, 'sha256': v.sha256, **reviews.fingerprint(v),
                  'before': before, 'after': target, 'submission_id': snapshot.pk if snapshot else None,
                  'evidence_id': evidence['evidence_id'] if evidence else None, 'fallback': next_version}
        if decision == 'continue':
            detail['risk_run_id'] = evidence['run_id']
        if comparison:
            detail.update(comparison_id=comparison['id'], duplicate_reason=duplicate_reason)
        record(v, actor, decision, detail)
        return {**version_dict(v), 'review_receipt': detail}

    payload = {'action':decision,'id':identifier,'revision':expected,'note':note}
    if submission_id is not None:
        payload['submission_id'] = submission_id
    if evidence_id is not None:
        payload['evidence_id'] = evidence_id
    if comparison_id is not None:
        payload['comparison_id'] = comparison_id
        payload['duplicate_reason'] = duplicate_reason
    if fallback_id is not _UNSET:
        payload['fallback_id'] = fallback_id
    return receipted(actor, key, payload, action)


def published_risk(version):
    from . import reviews
    run = version.retests.filter(submission__isnull=True, status='failed').order_by('-pk').first()
    if not run or run.fingerprint != reviews.fingerprint(version):
        return None
    evidence_id = f'retest:{run.pk}'
    if Audit.objects.filter(version=version, action='continue', detail__evidence_id=evidence_id).exists():
        return None
    return {'evidence_id': evidence_id, 'run_id': run.pk, 'message': run.result.get('message', '')}


def private_draft(actor,source,kind):
    require_user(actor);v=public_version(source)
    if kind not in {'role','feedback'} or (kind=='role' and v.item.kind!='role'):raise MarketError('not_found','草稿类型不存在',404)
    d=PrivateDraft.objects.filter(owner=actor,source=v,kind=kind).first()
    if kind=='role' and d is None:approved_artifact(v)
    content=d.content if d else v.content['role'] if kind=='role' else {'description':'','steps':''}
    return {'revision':d.revision if d else 0,'content':content,'source':{'item_id':v.item_id,'version':v.number,'version_id':v.id},'saved':bool(d),'bindings':bindings(v,content) if kind=='role' else None,'execution':{'schedules_enabled':False,'channels_enabled':False,'automatic_execution_enabled':False}}

def save_private_draft(actor,source,kind,expected,content):
    require_user(actor)
    with transaction.atomic():
        v=public_version(source)
        if kind not in {'role','feedback'} or (kind=='role' and v.item.kind!='role'):raise MarketError('not_found','草稿类型不存在',404)
        if kind=='role':content=validate_role(content,False)
        elif not isinstance(content,dict) or set(content)!={'description','steps'}:raise MarketError('validation','反馈草稿字段不正确')
        else:content={k:text(content[k],k,limit=10000) for k in content}
        d=PrivateDraft.objects.filter(owner=actor,source=v,kind=kind).first()
        if kind=='role' and d is None:approved_artifact(v)
        if d:
            if d.revision!=expected or not PrivateDraft.objects.filter(pk=d.pk,revision=expected).update(content=content,revision=expected+1,updated=timezone.now()):raise MarketError('revision_conflict','私人草稿有新修改，请刷新后继续',409)
        else:
            if expected!=0:raise MarketError('revision_conflict','草稿版本不正确',409)
            PrivateDraft.objects.create(owner=actor,source=v,kind=kind,content=content)
    return private_draft(actor,source,kind)

def feedback_dict(feedback):
    return {'id': feedback.pk, 'version_id': feedback.version_id, 'version': feedback.version.number,
            'description': feedback.description, 'steps': feedback.steps, 'author': feedback.author.username,
            'state': feedback.state, 'revision': feedback.revision, 'resolution': feedback.resolution,
            'created': feedback.created.isoformat(),
            'replies': [{'id': reply.pk, 'text': reply.text, 'author': reply.author.username, 'at': reply.at.isoformat()}
                        for reply in feedback.replies.select_related('author').order_by('pk')]}


def add_feedback(actor, identifier, description, steps, key, draft_revision=None):
    require_user(actor)
    text(description, 'description', True, 10000)
    text(steps, 'steps', limit=10000)
    if draft_revision is not None and (type(draft_revision) is not int or draft_revision < 0):
        raise MarketError('validation', '反馈草稿修订不正确')

    def action():
        version = public_version(identifier)
        feedback = Feedback.objects.create(version=version, author=actor, description=description, steps=steps)
        if draft_revision:
            PrivateDraft.objects.filter(owner=actor, source=version, kind='feedback',
                                        revision=draft_revision, content={'description':description,'steps':steps}).delete()
        return feedback_dict(feedback)

    payload = {'action':'feedback','id':identifier,'description':description,'steps':steps}
    if draft_revision is not None:
        payload['draft_revision'] = draft_revision
    return receipted(actor,key,payload,action)


def reply_feedback(actor, identifier, reply, state, key, *, expected=None, resolution_kind=None, fix_version_id=None):
    require_user(actor)
    text(reply,'reply',True,10000)
    if not isinstance(state, str) or state not in {'answered', 'resolved', 'open'}:
        raise MarketError('validation','反馈状态不正确')

    def action():
        feedback = Feedback.objects.select_related('version__item__app').filter(pk=identifier).first()
        if feedback is None:
            raise MarketError('not_found','反馈不存在',404)
        reviewer = has_role(actor, 'reviewers')
        if feedback.version.item.app.owner_id != actor.pk and not reviewer:
            raise MarketError('forbidden','只有作者或审核者能处理反馈',403)
        if type(expected) is not int or expected != feedback.revision:
            raise MarketError('revision_conflict', '反馈已更新，请读取最新状态和修订', 409)
        allowed = {'open': ('answered',), 'answered': ('answered','resolved'), 'resolved': ('open',)}
        if state not in allowed[feedback.state]:
            raise MarketError('state', '当前反馈状态不允许此操作，请先答复或重开', 409)
        resolution = {}
        if state == 'resolved':
            if resolution_kind not in ('explanation', 'fixed_version'):
                raise MarketError('validation', '请选择以说明或确切修复版本结案')
            resolution = {'kind': resolution_kind, 'reason': reply}
            if resolution_kind == 'fixed_version':
                if type(fix_version_id) is not int or fix_version_id == feedback.version_id:
                    raise MarketError('validation', '请选择同一商品已发布的修复版本')
                fix = public_version(fix_version_id)
                if fix.item_id != feedback.version.item_id:
                    raise MarketError('validation', '修复版本须属于同一商品')
                approved_artifact(fix)
                resolution.update(version_id=fix.pk, version=fix.number, sha256=fix.sha256)
        previous = feedback.state
        changed = Feedback.objects.filter(pk=feedback.pk, revision=expected).update(state=state, revision=expected+1)
        if not changed:
            raise MarketError('revision_conflict', '反馈已被其他操作更新，请刷新', 409)
        response = Reply.objects.create(feedback=feedback, author=actor, text=reply)
        if resolution:
            resolution['reply_id'] = response.pk
        Feedback.objects.filter(pk=feedback.pk).update(resolution=resolution)
        record(feedback.version, actor, 'feedback_'+state, {
            'feedback_id': feedback.pk, 'from': previous, 'to': state, 'revision': expected+1,
            'reply_id': response.pk, 'reason': reply, 'resolution': resolution,
        })
        feedback.refresh_from_db()
        return feedback_dict(feedback)

    payload = {'action':'reply','id':identifier,'reply':reply,'state':state}
    if expected is not None:
        payload.update(revision=expected, resolution_kind=resolution_kind, fix_version_id=fix_version_id)
    return receipted(actor,key,payload,action)
