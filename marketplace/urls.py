from django.urls import path,re_path
from market import federation, http, role_contributions
from market.source_archive import download_source
urlpatterns=[path('source.zip',download_source),path('oidc/login',federation.start),path('oidc/callback',federation.callback),path('assets/<str:revision>/<path:name>',http.asset),path('api/v1/integration/robot-contributions',role_contributions.handoff),path('api/v1/<path:route>',http.api),path('',http.home),re_path(r'^(?!api/|static/).*$',http.home)]
