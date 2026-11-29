from django.urls import path

from . import account_views, auth_views


urlpatterns = [
    path("auth/register", auth_views.RegisterView.as_view(), name="api-auth-register"),
    path("auth/resend-code", auth_views.ResendCodeView.as_view(), name="api-auth-resend-code"),
    path("auth/verify-email", auth_views.VerifyEmailView.as_view(), name="api-auth-verify-email"),
    path("auth/login", auth_views.LoginView.as_view(), name="api-auth-login"),
    path("auth/logout", auth_views.LogoutView.as_view(), name="api-auth-logout"),
    path("auth/refresh", auth_views.RefreshTokenView.as_view(), name="api-auth-refresh"),
    path("auth/password/forgot", auth_views.ForgotPasswordView.as_view(), name="api-auth-forgot-password"),
    path("auth/password/verify-otp", auth_views.VerifyResetCodeView.as_view(), name="api-auth-verify-reset-code"),
    path("auth/password/reset", auth_views.ResetPasswordView.as_view(), name="api-auth-reset-password"),
    path("account", account_views.AccountDetailView.as_view(), name="api-account"),
    path("account/preferences", account_views.AccountPreferencesView.as_view(), name="api-account-preferences"),
    path("account/email/change", account_views.ChangeEmailView.as_view(), name="api-account-change-email"),
    path("account/email/verify", account_views.ConfirmEmailView.as_view(), name="api-account-confirm-email"),
    path("account/password/change", account_views.ChangePasswordView.as_view(), name="api-account-change-password"),
    path("account/deletion/request", account_views.RequestDeletionCodeView.as_view(), name="api-account-request-deletion-code"),
    path("account/deletion/verify", account_views.DeleteAccountView.as_view(), name="api-account-delete"),
]
