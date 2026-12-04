from django.urls import include, path
from rest_framework.routers import DefaultRouter

from accounts.views import UserViewSet
from . import views

router = DefaultRouter()
for prefix, viewset, basename in [
    ('users', UserViewSet, 'users'),
    ('events', views.EventViewSet, 'events'),
    ('people', views.PersonViewSet, 'people'),
    ('registrations', views.RegistrationViewSet, 'registrations'),
    ('attendance', views.AttendanceViewSet, 'attendance'),
    ('call-outcomes', views.CallOutcomeViewSet, 'call-outcomes'),
    ('notes', views.NoteViewSet, 'notes'),
    ('follow-ups', views.CallbackViewSet, 'follow-ups'),
    ('feedback', views.FeedbackViewSet, 'feedback'),
    ('calls', views.EventCallViewSet, 'calls'),
    ('activities', views.ActivityViewSet, 'activities'),
    ('sync-runs', views.SyncRunViewSet, 'sync-runs'),
]:
    router.register(prefix, viewset, basename=basename)

urlpatterns = [
    path('auth/', include('accounts.urls')),
    path('dashboard/', views.DashboardView.as_view()),
    path('reports/', views.ReportView.as_view()),
    path('stats/', views.StatsView.as_view()),
    path('my/calls/', views.MyCallsView.as_view()),
    path('email-templates/', views.EmailTemplatesView.as_view()),
    path('email-templates/preview/', views.EmailTemplatePreviewView.as_view()),
    path('email-templates/<uuid:pk>/', views.EmailTemplateView.as_view()),
    path('integration/agent-tasks/', views.IntegrationAgentTasksView.as_view()),
    path('integration/summary/', views.IntegrationSummaryView.as_view()),
    path('integration/sync/', views.IntegrationSyncView.as_view()),
    path('integration/calls/', views.IntegrationCallsView.as_view()),
    path('integration/zoom-attendance/', views.IntegrationZoomAttendanceView.as_view()),
    path('integration/recording-emails/', views.IntegrationRecordingEmailsView.as_view()),
    path('integration/allocations/', views.IntegrationAllocationsView.as_view()),
    path('', include(router.urls)),
]
