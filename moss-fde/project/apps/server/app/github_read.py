"""Bounded read-only GitHub PR facts through the host's existing gh identity."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

FIELDS='number,url,title,state,isDraft,headRefName,headRefOid,baseRefName,baseRefOid,mergeCommit,mergedAt,updatedAt,statusCheckRollup,mergeStateStatus'


def canonical_pr(url, allowed_repositories):
    match=re.fullmatch(r'https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/pull/([1-9][0-9]{0,9})',url) if isinstance(url,str) else None
    if not match or not isinstance(allowed_repositories,list) or f'{match[1]}/{match[2]}' not in allowed_repositories:
        raise ValueError('只允许读取已批准仓库的GitHub PR链接')
    return url,f'{match[1]}/{match[2]}',int(match[3])


def read_pr(url, allowed_repositories):
    canonical,repository,number=canonical_pr(url,allowed_repositories)
    snapshot={'status':'failed','pr_url':canonical,'observed_at':datetime.now(timezone.utc).isoformat()}
    executable='/opt/homebrew/bin/gh' if Path('/opt/homebrew/bin/gh').is_file() else shutil.which('gh')
    if not executable:return {**snapshot,'error':'GitHub只读服务未接通'}
    env={key:value for key,value in os.environ.items() if key!='GH_DEBUG'}
    try:
        with tempfile.TemporaryFile() as output:
            result=subprocess.run([executable,'pr','view',canonical,'--json',FIELDS],stdout=output,stderr=subprocess.DEVNULL,env=env,timeout=15,check=False)
            if result.returncode:return {**snapshot,'error':'GitHub未接通或当前授权无权读取'}
            output.seek(0);raw=output.read(1048577)
        if len(raw)>1048576:raise ValueError('too_large')
        data=json.loads(raw)
        if not isinstance(data,dict) or data.get('number')!=number or data.get('url')!=canonical:raise ValueError('invalid_pr')
        def text(key):
            value=data.get(key)
            return value[:2000] if isinstance(value,str) else None
        checks_raw=data.get('statusCheckRollup')
        checks=[]
        if isinstance(checks_raw,list):
            for item in checks_raw[:1000]:
                if not isinstance(item,dict):continue
                checks.append({'name':str(item.get('name') or item.get('context') or '')[:500], 'status':str(item.get('status') or item.get('state') or '')[:80], 'conclusion':str(item.get('conclusion') or item.get('state') or '')[:80]})
        merge=data.get('mergeCommit')
        facts={'repository':repository,'number':number,'url':canonical,'title':text('title'),'state':text('state'),'draft':data.get('isDraft') is True,'head_branch':text('headRefName'),'head_commit':text('headRefOid'),'base_branch':text('baseRefName'),'base_commit':text('baseRefOid'),'merge_commit':merge.get('oid') if isinstance(merge,dict) and isinstance(merge.get('oid'),str) else None,'merged_at':text('mergedAt'),'updated_at':text('updatedAt'),'merge_state':text('mergeStateStatus'),'checks':checks,'checks_complete':isinstance(checks_raw,list) and len(checks_raw)<=1000 and all(isinstance(item,dict) for item in checks_raw)}
        return {**snapshot,'status':'fresh','facts':facts}
    except subprocess.TimeoutExpired:return {**snapshot,'error':'GitHub读取超时，请稍后重试'}
    except (OSError,ValueError,TypeError,RecursionError):return {**snapshot,'error':'GitHub只读服务未接通或返回无效数据'}
