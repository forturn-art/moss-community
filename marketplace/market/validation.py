"""Untrusted content validation; no uploaded code executes in this process."""
import base64
import hashlib
import gzip
import io
import json
import re
import tarfile
import tomllib
from pathlib import PurePosixPath
from PIL import Image

MAX_PACKAGE=20*1024*1024
MAX_EXPANDED=60*1024*1024
ROLE_FIELDS={
'name','avatar','identity','responsibility','personality','tags','expertise',
'conversation_style','greeting','instructions','example_question','example_answer',
'skills','model_preference','memory_preference','materials_requirement','plan_requirement','channel_requirement'}
REQUIRED_ROLE={'name','identity','responsibility','personality','greeting','instructions'}
AVATARS={'nucleus','flow','echo','prism'}
CONFIG_LIFECYCLE=('configuration_read','consumer_applied','disabled_fallback','restored')

class ValidationError(ValueError):
    def __init__(self,message,fields=None):super().__init__(message);self.fields=fields or {}

def canonical(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
def digest(value):return hashlib.sha256(value).hexdigest()

def text(value,field,required=False,limit=20000):
    if not isinstance(value,str):raise ValidationError(f'{field} 必须是文字',{field:'必须是文字'})
    if len(value)>limit:raise ValidationError(f'{field} 超出{limit}字符',{field:'内容过长'})
    if required and not value.strip():raise ValidationError(f'{field} 不能为空',{field:'请填写此项'})
    return value

def validate_role(value,complete=True):
    if not isinstance(value,dict):raise ValidationError('role 必须是配置对象')
    unknown=set(value)-ROLE_FIELDS
    if unknown:raise ValidationError('不允许复制或发布字段：'+','.join(sorted(unknown)),{k:'不允许的字段' for k in unknown})
    result={};errors={}
    for k in ROLE_FIELDS-{'skills','tags'}:
        v=value.get(k,'flow' if k=='avatar' else '')
        try:result[k]=text(v,k,complete and k in REQUIRED_ROLE)
        except ValidationError as e:errors.update(e.fields)
    if result.get('avatar') not in AVATARS:errors['avatar']='请选择已有数字形象'
    tags=value.get('tags',[])
    if not isinstance(tags,list) or len(tags)>12 or any(not isinstance(x,str) or not x.strip() or len(x)>40 for x in tags):errors['tags']='最多12个非空性格标签'
    else:result['tags']=tags
    skills=value.get('skills',[])
    if not isinstance(skills,list) or len(skills)>40:errors['skills']='技能引用格式错误'
    else:
        result['skills']=[]
        for i,s in enumerate(skills):
            if not isinstance(s,dict) or set(s)-{'id','version','capability'} or not isinstance(s.get('id'),str) or not re.fullmatch(r'[a-z0-9][a-z0-9_.-]{1,99}',s.get('id','')):
                errors['skills']=f'第{i+1}项技能引用必须只有稳定标识、版本及能力要求';continue
            result['skills'].append({k:text(s.get(k,''),'skills.'+k,limit=200) for k in ['id','version','capability']})
    # Only preferences are admitted; credentials, actual permissions and history have no schema slot.
    raw=canonical(result).decode()
    if re.search(r'(?:sk-[A-Za-z0-9_-]{16,}|-----BEGIN (?:RSA |OPENSSH )?PRIVATE KEY-----|Bearer\s+[A-Za-z0-9._-]{20,})',raw):errors['role']='检测到凭据，请删除后保存'
    if errors:raise ValidationError('请修正标出的角色配置',errors)
    return result

def validate_content(value,kind,complete=True):
    allowed={'name','summary','description','industries','purpose','license','changes','compatibility','dependencies','permissions','steps','result','images','icon','role','reference_case','source_url','source_revision'}
    if not isinstance(value,dict) or set(value)-allowed:raise ValidationError('商品字段不正确')
    out={}
    required={'name','summary','description','license','changes'}
    for k in allowed-{'industries','dependencies','permissions','images','role','reference_case','source_url','source_revision'}:
        out[k]=text(value.get(k,''),k,complete and k in required and (k!='name' or kind!='role'),limit=20000 if k in {'description','steps','changes'} else 2000)
    for k in ['industries','dependencies','permissions']:
        v=value.get(k,[])
        if not isinstance(v,list) or len(v)>40 or any(not isinstance(x,str) or not x.strip() or len(x)>250 for x in v):raise ValidationError(f'{k} 列表格式错误',{k:'请填写非空文字列表'})
        out[k]=v
    if complete and not out['industries']:raise ValidationError('请至少选择一个行业',{'industries':'请选择行业'})
    if complete and not out['purpose'].strip():raise ValidationError('请填写用途',{'purpose':'请选择用途'})
    if out['icon'] not in {'chart','search','document','shield','plus','news','clock','tool',''}:raise ValidationError('icon 不正确')
    images=value.get('images',[])
    if not isinstance(images,list) or len(images)>6:raise ValidationError('最多6张介绍图片')
    out['images']=[]
    for i,v in enumerate(images):
        if not isinstance(v,dict) or set(v)!={'name','caption','data'}:raise ValidationError(f'images[{i}] 字段不正确')
        match=re.fullmatch(r'data:image/(png|jpeg|webp);base64,([A-Za-z0-9+/=]+)',v['data']) if isinstance(v['data'],str) else None
        if not match or len(v['data'])>4*1024*1024:raise ValidationError(f'images[{i}] 只接受3MiB以内PNG/JPEG/WebP图片')
        try:
            raw=base64.b64decode(match[2],validate=True)
            with Image.open(io.BytesIO(raw)) as im:
                if im.width>6000 or im.height>6000 or im.width*im.height>16_000_000:raise ValueError()
                fmt=im.format.lower();im.verify()
                if fmt not in {'png','jpeg','webp'} or fmt!=match[1]:raise ValueError()
        except Exception:raise ValidationError(f'images[{i}] 图片损坏或超出尺寸') from None
        out['images'].append({'name':text(v['name'],f'images.{i}.name',True,100),'caption':text(v['caption'],f'images.{i}.caption',limit=500),'data':v['data']})
    if kind=='role':
        out['role']=validate_role(value.get('role',{}),complete)
        out['name']=out['role']['name']
    elif value.get('role'):raise ValidationError('工具插件不能包含机器人配置')
    if kind=='plugin':
        out['reference_case']=validate_reference_case(value.get('reference_case'))
        origin_url=text(value.get('source_url',''),'source_url',limit=400)
        origin_revision=text(value.get('source_revision',''),'source_revision',limit=160)
        if bool(origin_url) != bool(origin_revision):
            raise ValidationError('源码地址与固定版本需同时填写',{'source_url':'请填写两项或都留空'})
        if origin_url:
            from urllib.parse import urlsplit
            try:
                parsed=urlsplit(origin_url)
                acceptable=(parsed.scheme=='https' and parsed.hostname and not parsed.username
                            and not parsed.password and not parsed.query and not parsed.fragment)
            except ValueError:
                acceptable=False
            if not acceptable:
                raise ValidationError('源码地址须为公开 HTTPS 地址',{'source_url':'请移除凭据、查询及片段'})
            out.update(source_url=origin_url,source_revision=origin_revision)
    elif value.get('reference_case'):raise ValidationError('角色配置不运行插件参考用例')
    return out

def validate_reference_case(value):
    if value is None:return None
    if not isinstance(value,dict) or set(value)!={'description','method','arguments','input','expected'}:raise ValidationError('参考用例字段不完整',{'reference_case':'需填写说明、方法、参数形式、输入和预期结果'})
    text(value['description'],'reference_case.description',True,1000)
    if not isinstance(value['input'],dict) or not isinstance(value['expected'],dict) or not value['expected']:raise ValidationError('参考输入及非空预期须是JSON对象',{'reference_case':'请填写有效输入与非空业务预期'})
    if value['method']=='config_only':
        if value['arguments']!='none' or value['input']:
            raise ValidationError('配置型参考用例使用 none 参数形式和空 JSON 对象',{'reference_case':'请清空调用参数'})
        expected=value['expected']
        result=expected.get('result')
        if expected.get('ok') is not True or not isinstance(result,dict) or any(result.get(key) is not True for key in CONFIG_LIFECYCLE):
            raise ValidationError('配置型用例须验证配置读回、消费生效、停用回退和恢复',{'reference_case':'四项预期均须为 true'})
    elif value['method'] not in ['query','invoke'] or value['arguments'] not in ['payload','payload_principal']:
        raise ValidationError('参考调用方式不正确',{'reference_case':'query/invoke 使用 payload 或 payload+principal'})
    if len(canonical(value))>32768:raise ValidationError('参考用例超过32KiB',{'reference_case':'输入或预期过大'})
    return value

def inspect_package(data,version):
    if len(data)>MAX_PACKAGE:raise ValidationError('包超过20MiB上限')
    files={};total=0
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as compressed:
            expanded=compressed.read(MAX_EXPANDED+1)
        if len(expanded)>MAX_EXPANDED:raise ValidationError('解压总大小超过60MiB上限')
        with tarfile.open(fileobj=io.BytesIO(expanded),mode='r:') as archive:
            for i,m in enumerate(archive):
                if i>=1200:raise ValidationError('包成员超过1200项')
                p=PurePosixPath(m.name)
                if p.is_absolute() or '..' in p.parts or '\\' in m.name or not p.parts:raise ValidationError(f'危险路径：{m.name}')
                if not (m.isfile() or m.isdir()):raise ValidationError(f'不允许链接或特殊文件：{m.name}')
                if not m.isfile():continue
                if m.size>10*1024*1024 or total+m.size>MAX_EXPANDED:raise ValidationError(f'解包大小超限：{m.name}')
                normalized=str(p)
                if normalized in files:raise ValidationError(f'重复成员：{m.name}')
                stream=archive.extractfile(m)
                with stream:raw=stream.read(m.size+1)
                if len(raw)!=m.size:raise ValidationError(f'成员大小不符：{m.name}')
                files[normalized]=raw;total+=len(raw)
    except (tarfile.TarError,EOFError,OSError):raise ValidationError('文件不是完整的tar.gz源码包') from None
    manifests=[n for n in files if PurePosixPath(n).name=='plugin.json' and len(PurePosixPath(n).parts)<=2]
    if len(manifests)!=1:raise ValidationError('包根目录必须有且只有一个plugin.json')
    manifest_path=PurePosixPath(manifests[0]);prefix=manifest_path.parent
    try:m=json.loads(files[str(manifest_path)])
    except (ValueError,UnicodeError):raise ValidationError('plugin.json 不是有效JSON') from None
    if not isinstance(m,dict):raise ValidationError('plugin.json 根必须是对象')
    h=m.get('hosting',{})
    if not isinstance(h,dict):raise ValidationError('plugin.json.hosting 必须是对象')
    errors={}
    if m.get('version')!=version:errors['plugin.json.version']='必须与发布版本一致'
    if not isinstance(m.get('plugin_type'),str) or not re.fullmatch(r'[a-z0-9][a-z0-9_.-]{1,99}',m.get('plugin_type','')):errors['plugin.json.plugin_type']='缺少稳定插件标识'
    if type(h.get('api_version')) is not int or h.get('api_version')!=1:errors['plugin.json.hosting.api_version']='只支持公开API代次1'
    if not isinstance(h.get('entrypoint'),str) or not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*:[A-Za-z_]\w*',h.get('entrypoint','')):errors['plugin.json.hosting.entrypoint']='需要module:factory形式的公开入口'
    py=h.get('python_path','src')
    if not isinstance(py,str) or PurePosixPath(py).is_absolute() or '..' in PurePosixPath(py).parts:errors['plugin.json.hosting.python_path']='必须是包内相对路径'
    interface=h.get('interface',{})
    mode=interface.get('mode') if isinstance(interface,dict) else None
    if mode not in {'query','invoke','config_only'}:errors['plugin.json.hosting.interface.mode']='不支持的公开接口模式'
    if mode=='config_only' and (not isinstance(m.get('config_schema'),dict) or not m['config_schema']):
        errors['plugin.json.config_schema']='配置型插件须提供非空配置声明'
    if not isinstance(h.get('dependencies',[]),list) or any(not isinstance(x,str) or not x.strip() for x in h.get('dependencies',[])):errors['plugin.json.hosting.dependencies']='必须是依赖列表'
    if not isinstance(h.get('required_permissions',[]),list) or any(not isinstance(x,str) or not x.strip() for x in h.get('required_permissions',[])):errors['plugin.json.hosting.required_permissions']='必须是权限列表'
    project_path=str(prefix/'pyproject.toml');project={}
    try:
        project=tomllib.loads(files.get(project_path,b'').decode())['project']
        if not isinstance(project,dict):raise ValueError()
        if project.get('version')!=version:errors['pyproject.toml.project.version']='必须与发布版本一致'
    except (ValueError,KeyError,UnicodeError):errors['pyproject.toml']='缺少有效项目声明'
    if not isinstance(project,dict):project={}
    from packaging.requirements import Requirement,InvalidRequirement
    from packaging.specifiers import SpecifierSet,InvalidSpecifier
    try:
        if not isinstance(project.get('requires-python'),str) or not project['requires-python'].strip():raise ValueError()
        SpecifierSet(project['requires-python'])
    except (ValueError,KeyError,InvalidSpecifier):errors['pyproject.toml.project.requires-python']='缺少有效Python兼容范围'
    dependencies=project.get('dependencies',[])
    if not isinstance(dependencies,list):errors['pyproject.toml.project.dependencies']='必须是依赖列表'
    else:
        for dependency in dependencies:
            try:Requirement(dependency)
            except (TypeError,InvalidRequirement):errors['pyproject.toml.project.dependencies']='存在无效依赖要求'
    if errors:raise ValidationError('包声明检查失败',errors)
    return {'manifest':m,'project':project,'prefix':str(prefix),'files':files,'expanded_bytes':total,'sha256':digest(data),'signature':'未提供独立作者签名；工件SHA256绑定异人审核记录'}
