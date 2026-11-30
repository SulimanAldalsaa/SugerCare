# حسابات SugarCare

من مجلد `backend` فعّل البيئة الافتراضية، وثبّت `requirements.txt`، ثم شغّل `python manage.py migrate` و`python manage.py runserver`. يستخدم تسجيل الدخول رموز JWT القياسية عبر `SimpleJWT` (`access` لمدة 5 دقائق و`refresh` لمدة 7 أيام مع التدوير التلقائي والقائمة السوداء عند التجديد أو الخروج). يتطلب النشر HTTPS.

## تجربة واجهة REST

أرسل البيانات بصيغة `application/json`. المسارات المحمية تتطلب ترويسة `Authorization: Bearer <access>`.

| الطلب | البيانات | نتيجة النجاح |
| --- | --- | --- |
| `POST /api/auth/register` | `email`، `password`، `time_zone` (اختياري) | `202` قبول طلب التسجيل |
| `POST /api/auth/resend-code` | `email` | `202` قبول طلب إعادة الإرسال |
| `POST /api/auth/verify-email` | `email`، `otp` | `200` تفعيل الحساب |
| `POST /api/auth/login` | `email`، `password`، `time_zone` (اختياري) | `200` مع `access` و`refresh` |
| `POST /api/auth/refresh` | `refresh` | `200` مع `access` و`refresh` جديدين |
| `POST /api/auth/logout` | `refresh` | `200` إبطال رمز التحديث |
| `POST /api/auth/password/forgot` | `email` | `202` قبول طلب الاسترجاع |
| `POST /api/auth/password/verify-otp` | `email`، `otp` | `200` مع `reset_token` |
| `POST /api/auth/password/reset` | `email`، `reset_token`، `new_password` | `200` تحديث كلمة المرور |
| `GET /api/account` | Bearer | `200` بيانات الحساب |
| `PATCH /api/account/preferences` | Bearer، `time_zone` | `200` حفظ التفضيلات |
| `POST /api/account/email/change` | Bearer، `new_email` | `202` إرسال رمز التأكيد |
| `POST /api/account/email/verify` | Bearer، `new_email`، `otp` | `200` تأكيد تغيير البريد |
| `POST /api/account/password/change` | Bearer، `current_password`، `new_password` | `200` تحديث كلمة المرور |
| `POST /api/account/deletion/request` | Bearer، `confirm: true` | `202` إرسال رمز الحذف |
| `POST /api/account/deletion/verify` | Bearer، `otp` | `200` حذف الحساب |

يمكن إرسال `time_zone` عند التسجيل والدخول إذا اكتشفها المتصفح، مثل `Asia/Hebron`. عند تعذّر الاكتشاف تستمر العملية. تعديل المنطقة صراحةً عبر `PATCH /api/account/preferences` يتطلب اسماً صالحاً أو سلسلة فارغة لمسحها، وإلا يرجع خطأ `400` للحقل.

تتطلب كلمة المرور ثمانية محارف على الأقل تتضمن حرفاً كبيراً وصغيراً ورقماً ورمزاً خاصاً، وتخضع لمدققات كلمات المرور في Django.

تشترك أغراض الرموز الأربعة (`register`، `recover`، `email`، `delete`) في مهلة دقيقة بين طلبات الإصدار وحدّ خمس محاولات إصدار للحساب خلال ساعة، بما فيها محاولات التسليم الفاشلة. كما يقيّد DRF Throttling (`HashedAnonRateThrottle` و`PatientUserRateThrottle` و`HashedScopedRateThrottle`) معدل الطلبات عبر `DEFAULT_THROTTLE_RATES` مع إرجاع ترويسة `Retry-After` عند `429` (يُستحسن ربط `CACHES` بـ Redis في الإنتاج متعدد العمليات). تعيد أخطاء الواجهة رمزاً ثابتاً في `code` ورسالة عربية في `message` (مع `field` عند خطأ التحقق لحقل معيّن).

## إعداد البريد والبيئة والوكيل العكسي

يقرأ Django الإعدادات التالية من ملف `.env` المحلي بجانب `manage.py`. استعمل حساب إرسال تملكه.

```dotenv
EMAIL_HOST=smtp.example.org
EMAIL_PORT=587
EMAIL_USE_TLS=true
EMAIL_USE_SSL=false
EMAIL_HOST_USER=
EMAIL_HOST_PASSWORD=
DEFAULT_FROM_EMAIL=
```

متغيرات إضافية مهمة للإنتاج وتطبيقات الويب:

- `ACCOUNT_SIGNING_KEY` (بحد أدنى 32 محرفاً في الإنتاج).
- `REDIS_URL` (مثل `redis://127.0.0.1:16379/1` لربط `CACHES` بـ Redis في الإنتاج والتشغيل المحلي؛ في غيابه وأثناء الاختبارات يعمل `LocMemCache` تلقائياً).
- `TRUSTED_PROXY_COUNT` (مثلاً `1` خلف وكيل عكسي) و`DJANGO_SECURE_PROXY_SSL_HEADER=HTTP_X_FORWARDED_PROTO,https`.
- `CORS_ALLOWED_ORIGINS` مفصولة بفواصل عند استضافة الواجهة على أصل مختلف (تظهر `/swagger/` و`/api/schema/` تلقائياً عند `DJANGO_DEBUG=true`).

## التشغيل الدوري

شغّل `python manage.py cleanup_accounts` دورياً لحذف التسجيلات المعلّقة (> 7 أيام)، ورموز التحقق القديمة (> يوم)، والرموز المنتهية في القائمة السوداء لـ `SimpleJWT` (`flushexpiredtokens`).

## الاختبار

يشغّل `python manage.py test apps.accounts` الاختبارات على PostgreSQL (يتطلب صلاحية `CREATEDB` لمستخدم القاعدة). للتشغيل السريع عند عدم توفر صلاحية إنشاء قاعدة اختبار على PostgreSQL يمكن استخدام `$env:DJANGO_TEST_DB="sqlite"; python manage.py test apps.accounts` (ملاحظة: SQLite لا تختبر أقفال الصفوف `SELECT FOR UPDATE` الفعلية لـ PostgreSQL).

## النشر

اضبط `DJANGO_SETTINGS_MODULE=config.production` و`DJANGO_ALLOWED_HOSTS` في بيئة تشغيل الخادم. افصل أسماء المضيفين بفواصل وشغّل `python manage.py check --deploy` بنفس الإعدادات.
