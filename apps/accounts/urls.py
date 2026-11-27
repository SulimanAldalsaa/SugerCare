from django.urls import path

from . import views


urlpatterns = [
    path("auth/csrf", views.csrf_cookie, name="api-auth-csrf"),
    path("auth/register", views.RegisterView.as_view(), name="api-auth-register"),
    path("auth/resend-code", views.ResendCodeView.as_view(), name="api-auth-resend-code"),
    path("auth/verify-email", views.VerifyEmailView.as_view(), name="api-auth-verify-email"),
    path("auth/login", views.LoginView.as_view(), name="api-auth-login"),
    path("auth/logout", views.LogoutView.as_view(), name="api-auth-logout"),
    path("auth/refresh", views.RefreshTokenView.as_view(), name="api-auth-refresh"),
    path("auth/forgot-password", views.ForgotPasswordView.as_view(), name="api-auth-forgot-password"),
    path("auth/verify-reset-code", views.VerifyResetCodeView.as_view(), name="api-auth-verify-reset-code"),
    path("auth/reset-password", views.ResetPasswordView.as_view(), name="api-auth-reset-password"),
    path("account", views.AccountDetailView.as_view(), name="api-account"),
    path("account/change-email", views.ChangeEmailView.as_view(), name="api-account-change-email"),
    path("account/confirm-email", views.ConfirmEmailView.as_view(), name="api-account-confirm-email"),
    path("account/change-password", views.ChangePasswordView.as_view(), name="api-account-change-password"),
    path("account/request-deletion-code", views.RequestDeletionCodeView.as_view(), name="api-account-request-deletion-code"),
]

