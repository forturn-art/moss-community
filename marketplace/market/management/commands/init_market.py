"""Initialize community vocabulary and optionally create operator-named local accounts."""
import json
import os
import secrets

from django.conf import settings
from django.contrib.auth.models import Group, User
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from market.models import Vocabulary


class Command(BaseCommand):
    help = 'Initialize vocabulary. Supply three distinct, new usernames to provision local access.'

    def add_arguments(self, parser):
        for role in ('publisher', 'reviewer', 'reader'):
            parser.add_argument('--' + role)

    def handle(self, *args, **options):
        roles = {'publisher': 'publishers', 'reviewer': 'reviewers', 'reader': None}
        users = {role: options[role] for role in roles}
        path = settings.STATE / 'local-accounts.json'
        created_file = False
        try:
            with transaction.atomic():
                for kind, names in {'industry': ('通用',), 'purpose': ('办公工具','数据分析','知识检索')}.items():
                    for name in names:
                        Vocabulary.objects.get_or_create(kind=kind, name=name)
                if not any(users.values()):
                    self.stdout.write('Initialized an empty community catalogue.')
                    return
                if not all(users.values()) or len(set(users.values())) != len(users):
                    raise CommandError('Supply three distinct usernames.')
                if User.objects.filter(username__in=users.values()).exists():
                    raise CommandError('Provisioning requires new usernames.')
                output = {}
                for role, username in users.items():
                    password = secrets.token_urlsafe(24)
                    user = User(username=username)
                    user.set_password(password)
                    user.full_clean()
                    user.save()
                    if roles[role]:
                        group, _ = Group.objects.get_or_create(name='market_' + roles[role])
                        user.groups.add(group)
                    output[role] = {'username': username, 'password': password}
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                created_file = True
                with os.fdopen(fd, 'w') as stream:
                    json.dump(output, stream)
                    stream.flush()
                    os.fsync(stream.fileno())
        except BaseException:
            if created_file:
                path.unlink(missing_ok=True)
            raise
        self.stdout.write('Initial credentials are in ' + str(path))
