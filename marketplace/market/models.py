"""Market-specific state extends upstream catalog and immutable releases."""
from django.conf import settings
from django.db import models

class Vocabulary(models.Model):
    kind=models.CharField(max_length=16,choices=[('industry','行业'),('purpose','用途')])
    name=models.CharField(max_length=60)
    class Meta:unique_together=[('kind','name')]

class Item(models.Model):
    app=models.OneToOneField('core.App',on_delete=models.CASCADE,primary_key=True,related_name='market_item')
    kind=models.CharField(max_length=12,choices=[('plugin','工具插件'),('role','机器人角色')])
    created=models.DateTimeField(auto_now_add=True)
    customer_access = models.JSONField(blank=True, default=None, null=True)
    audience_revision = models.PositiveIntegerField(default=0)

class Version(models.Model):
    item=models.ForeignKey(Item,on_delete=models.CASCADE,related_name='versions')
    number=models.CharField(max_length=64)
    revision=models.PositiveIntegerField(default=1)
    state=models.CharField(max_length=16,default='draft')
    content=models.JSONField(default=dict)
    artifact=models.BinaryField(default=bytes)
    sha256=models.CharField(max_length=64,blank=True)
    size=models.PositiveIntegerField(default=0)
    origin=models.CharField(max_length=12,default='author')
    check_status=models.CharField(max_length=16,default='not_checked')
    check_report=models.JSONField(default=dict)
    reviewer=models.ForeignKey(settings.AUTH_USER_MODEL,null=True,on_delete=models.PROTECT,related_name='market_reviews')
    review_note=models.TextField(blank=True)
    upstream_release=models.OneToOneField('core.AppRelease',null=True,on_delete=models.PROTECT,related_name='market_version')
    created=models.DateTimeField(auto_now_add=True)
    updated=models.DateTimeField(auto_now=True)
    class Meta:unique_together=[('item','number')]

class TrialInstallation(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    version = models.ForeignKey(Version, on_delete=models.PROTECT)
    sha256 = models.CharField(max_length=64)
    artifact = models.BinaryField()
    environment = models.JSONField()
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [('owner', 'version')]


class Audit(models.Model):
    version=models.ForeignKey(Version,on_delete=models.PROTECT)
    actor=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    action=models.CharField(max_length=32)
    detail=models.JSONField(default=dict)
    at=models.DateTimeField(auto_now_add=True)

class RequestReceipt(models.Model):
    owner=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.CASCADE)
    key=models.CharField(max_length=100)
    digest=models.CharField(max_length=64)
    result=models.JSONField()
    class Meta:unique_together=[('owner','key')]

class PrivateDraft(models.Model):
    owner=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.CASCADE)
    source=models.ForeignKey(Version,on_delete=models.PROTECT)
    kind=models.CharField(max_length=16)
    revision=models.PositiveIntegerField(default=1)
    content=models.JSONField(default=dict)
    updated=models.DateTimeField(auto_now=True)
    class Meta:unique_together=[('owner','source','kind')]

class Feedback(models.Model):
    version=models.ForeignKey(Version,on_delete=models.PROTECT,related_name='feedback')
    author=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    description=models.TextField()
    steps=models.TextField(blank=True)
    state=models.CharField(max_length=16,default='open')
    revision=models.PositiveIntegerField(default=1)
    resolution=models.JSONField(default=dict)
    created=models.DateTimeField(auto_now_add=True)

class Reply(models.Model):
    feedback=models.ForeignKey(Feedback,on_delete=models.CASCADE,related_name='replies')
    author=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    text=models.TextField()
    at=models.DateTimeField(auto_now_add=True)


class Submission(models.Model):
    version = models.ForeignKey(Version, on_delete=models.PROTECT, related_name='submissions')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    revision = models.PositiveIntegerField()
    content = models.JSONField()
    artifact = models.BinaryField()
    fingerprint = models.JSONField()
    first_check = models.JSONField()
    first_check_audit_id = models.PositiveIntegerField(null=True)
    policy = models.PositiveIntegerField()
    state = models.CharField(max_length=16, default='pending')
    decision_note = models.TextField(blank=True)
    created = models.DateTimeField(auto_now_add=True)
    reconstructed = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['version', 'revision'], name='market_submission_revision'),
            models.UniqueConstraint(fields=['version'], condition=models.Q(state='pending'),
                                    name='market_one_pending_submission'),
        ]


class Retest(models.Model):
    version = models.ForeignKey(Version, on_delete=models.PROTECT, related_name='retests')
    submission = models.ForeignKey(Submission, null=True, on_delete=models.PROTECT, related_name='retests')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    revision = models.PositiveIntegerField()
    fingerprint = models.JSONField()
    policy = models.PositiveIntegerField()
    status = models.CharField(max_length=16, default='running')
    result = models.JSONField(default=dict)
    started = models.DateTimeField(auto_now_add=True)
    expires = models.DateTimeField()
    ended = models.DateTimeField(null=True)
    late_result = models.JSONField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['version'], condition=models.Q(status='running'),
                                    name='market_one_running_retest'),
        ]
