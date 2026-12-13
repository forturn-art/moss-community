"""Translate each authenticated AAP's local identifiers into durable FDE identifiers."""
import hashlib
import hmac
import re

from .projection import anonymous, check, pack, ref, review_text, safe_sample

FIELDS = {"source_ref":"ia", "anonymous_id":"U", "bot_ref":"bot", "project_ref":"prj",
          "case_ref":"case", "release_ref":"rel"}
TOKEN = re.compile(r"(?<![A-Za-z0-9_])(?:(?:ia|bot|prj|case|rel)_[a-f0-9]{32}|U-[0-9A-F]{8})(?![A-Za-z0-9_])")


def bind(c, station):
    existing=c.row("SELECT * FROM station_sites WHERE tenant=:t AND site=:site",site=c.principal)
    if existing:
        check((existing["ref"],existing["position"],existing["legacy"])==
              (station["ref"],station["position"],station["legacy"]),"station_identity_conflict",409)
        return
    c.sql("""INSERT INTO station_sites(tenant,site,ref,position,legacy)
             VALUES(:t,:site,:ref,:position,:legacy)""",site=c.principal,ref=station["ref"],
          position=station["position"],legacy=station["legacy"])
    if not station["legacy"]: return
    # Reserve already-published keys before a new station can choose a display key.
    # Existing receipts, batches and findings keep their original foreign keys.
    where=" FROM records WHERE tenant=:t AND site=:site"
    fields={"ia":"ref",**{kind:"json_extract(body,'$."+field+"')" for field,kind in FIELDS.items()
                          if field!="source_ref"}}
    for kind,value in fields.items():
        c.sql("INSERT OR IGNORE INTO station_identifiers(tenant,site,kind,local,public) SELECT DISTINCT :t,:site,:kind,"
              +value+","+value+where+" AND "+value+" IS NOT NULL",site=c.principal,kind=kind)
    for query in ("SELECT person AS value FROM contributions","SELECT alias AS value FROM personal_lookups"):
        c.sql("INSERT OR IGNORE INTO station_identifiers SELECT :t,:site,'U',value,value FROM ("+
              query+" WHERE tenant=:t) WHERE value GLOB 'U-*'",site=c.principal)


def minted(c,kind,local,attempt):
    raw=hmac.new(c.secret,pack([c.tenant,c.principal,kind,local,attempt]).encode(),hashlib.sha256).hexdigest()
    return "U-"+raw[:8].upper() if kind=="U" else kind+"_"+raw[:32]


def public_id(c,kind,local,*,create=False):
    if kind=="U": anonymous(local)
    else: ref(local,kind)
    if local is None:return None
    row=c.row("SELECT public FROM station_identifiers WHERE tenant=:t AND site=:site AND kind=:kind AND local=:local",
              site=c.principal,kind=kind,local=local)
    if row: return row["public"]
    check(create,"not_found",404)
    attempt=0
    candidate=local if c.station["legacy"] else minted(c,kind,local,attempt)
    while (not c.station["legacy"] and candidate==local or
           c.row("SELECT 1 FROM station_identifiers WHERE tenant=:t AND kind=:kind AND public=:p",kind=kind,p=candidate)):
        attempt+=1
        candidate=minted(c,kind,local,attempt)
    c.sql("INSERT INTO station_identifiers VALUES(:t,:site,:kind,:local,:p)",site=c.principal,kind=kind,local=local,p=candidate)
    return candidate


def local_id(c,kind,value):
    row=c.need("SELECT local FROM station_identifiers WHERE tenant=:t AND site=:site AND kind=:kind AND public=:value",
               site=c.principal,kind=kind,value=value)
    return row["local"]


def convert_text(c, text, *, to_source=False, original_sample=False):
    def convert(match):
        value=match.group()
        kind="U" if value.startswith("U-") else value.partition("_")[0]
        if not to_source:
            return public_id(c,kind,value,create=True)
        row=c.row("SELECT local FROM station_identifiers WHERE tenant=:t AND site=:site AND kind=:kind AND public=:p",
                  site=c.principal,kind=kind,p=value)
        if row:return row["local"]
        # A pre-upgrade example can contain another local alias that never had
        # an indexed record. Returning the source its own sample preserves consent.
        if original_sample and c.station["legacy"]:return value
        return "〔人员〕" if kind=="U" else "〔来源〕"
    return TOKEN.sub(convert,text)


def convert_sample(c,sample,*,to_source=False):
    if not isinstance(sample,dict) or sample.get("kind")!="business_case":return sample
    return {"kind":"business_case",**{k:convert_text(c,sample[k],to_source=to_source,original_sample=True)
                                      for k in ("input","actual","expected")}}


def incoming(c,action,body):
    if action=="source.ingest":
        items=body.get("items")
        check(isinstance(items,list) and 0<len(items)<=100,"invalid_items")
        projected=[]
        for item in items:
            check(isinstance(item,dict) and not {"station_ref","station_label"} & item.keys(),"invalid_items")
            fields={"source_ref":"ia"} if item.get("withdrawn") is True else FIELDS
            mapped={**item,**{field:public_id(c,kind,item[field],create=True)
                             for field,kind in fields.items() if item.get(field) is not None}}
            if fields is FIELDS and isinstance(item.get("sample"),dict) and item["sample"].get("kind")=="business_case":
                mapped["sample"]=convert_sample(c,safe_sample(item["sample"]))
            projected.append(mapped)
        return {**body,"items":projected}
    if "source_ref" in body and action in {"source.content.put","source.withdraw","outbox.list"}:
        return {**body,"source_ref":public_id(c,"ia",body["source_ref"])}
    if action=="outbox.ack" and isinstance(body.get("review_detail"),str):
        text=review_text(body["review_detail"],600,checked=True,allow_empty=True)
        return {**body,"review_detail":convert_text(c,text)}
    return body


def outgoing(c,action,result):
    def origin(row):
        item=dict(row)
        if "source_ref" in row:item["source_ref"]=local_id(c,"ia",row["source_ref"])
        if "example" in row:item["example"]=convert_sample(c,row["example"],to_source=True)
        if "detail_draft" in row:item["detail_draft"]=convert_text(c,row["detail_draft"],to_source=True)
        return item
    if action=="source.identity.pending":
        result={**result,"items":[{**r,"anonymous_id":local_id(c,"U",r["anonymous_id"])} for r in result["items"]]}
    elif action in {"source.ingest","outbox.list"}:
        result={**result,"items":[origin(row) for row in result["items"]]}
    else:
        result=origin(result)
    return {**result,"station_ref":c.station["ref"]}


