"""Versioned lossless text parts fit the existing bounded record sanitizer."""
import hashlib
import re

PART=20000
MAX_TEXT=2*1024*1024

def pack_text(text):
    if len(text)>MAX_TEXT:raise ValueError('证据超过2Mi字符保留预算，未静默截断')
    parts=[text[i:i+PART] for i in range(0,len(text),PART)]
    return {'version':1,'groups':[parts[i:i+100] for i in range(0,len(parts),100)],
            'length':len(text),'sha256':hashlib.sha256(text.encode()).hexdigest()}

def unpack_text(value):
    if not isinstance(value,dict) or value.get('version')!=1:raise ValueError('invalid_evidence_parts')
    text=''.join(part for group in value['groups'] for part in group)
    if len(text)!=value['length'] or hashlib.sha256(text.encode()).hexdigest()!=value['sha256']:raise ValueError('evidence_changed')
    return text


def redact_text(value):
    value = re.sub(r'(?i)\b(?:Bearer\s+|sk-)[A-Za-z0-9._-]+', '[已隐藏凭据]', value)
    return re.sub(r'(?i)((?:api[_-]?key|password|secret|access[_-]?token)\s*[:=]\s*)[^\s,;]+', r'\1[已隐藏]', value)
