"""Public free Streamlit entry; never import/run the local dashboard here."""
import streamlit as st

from cloud_runtime import cloud_options,shared_cloud_engine,read_cloud_status
from opportunity_store import read_opportunities
from opportunity_view import render_opportunities,local_time

st.set_page_config(page_title='پایش عمومی ورود پول',page_icon='📊',layout='wide')
st.markdown('<style>h1,h2,h3,p{direction:rtl;text-align:right}</style>',unsafe_allow_html=True)
st.title('پایش عمومی ورود پول حقیقی')
st.caption('نسخه رایگان ابری | قیمت: ریال | مبالغ: تومان | زمان: تهران')
st.info('این سایت از نسخه ویندوز و بانک داده آن مستقل است. سرویس رایگان ممکن است بخوابد یا بازسازی شود؛ تاریخچه ابری دائمی نیست و پایش بدون وقفه تضمین نمی‌شود.')

try:
    options=cloud_options()
except (ValueError,TypeError):
    st.error('تنظیمات مالک سایت معتبر نیست؛ مقادیر TSE_CLOUD را در Secrets بررسی کنید.')
    st.stop()
engine=shared_cloud_engine(options)
show_advanced=st.sidebar.checkbox('نمایش ابزارهای پیشرفته و تب‌های قبلی',key='show_advanced')


@st.cache_data(ttl=5,max_entries=4,show_spinner=False)
def public_data(path,source):
    return read_opportunities(path,source)


@st.cache_data(ttl=5,max_entries=4,show_spinner=False)
def advanced_data(path,source):
    from public_advanced import read_public_analysis
    return read_public_analysis(path,source)


@st.fragment(run_every=5.)
def render():
    try:control=engine.touch()
    except OSError:
        st.error('راه‌اندازی فضای اجرای ابری ممکن نشد؛ مالک سایت باید گزارش اجرای Streamlit را بررسی کند.')
        return
    settings=engine.settings
    status=read_cloud_status(settings)
    # Never trust a local status file's path or an old process's running flag.
    status['source']='demo' if options.demo else 'live'
    if control not in {'active','shared'}:status['state']=control
    st.caption('وضعیت موتور: '+str(status.get('state','starting'))+' | آخرین دریافت تهران: '+local_time(status.get('last_snapshot')))
    if control=='disabled':st.warning('دریافت ابری توسط مالک سایت خاموش است؛ فقط داده‌های ثبت‌شده نمایش داده می‌شوند.')
    elif control=='starting':st.info('موتور مشترک ابری در حال شروع است؛ دریافت جداگانه‌ای برای هر بازدیدکننده ساخته نمی‌شود.')
    elif control=='backoff':st.error('موتور متوقف شده است؛ تلاش مجدد با فاصله حداقل پنج دقیقه انجام می‌شود. مالک سایت Logs را بررسی کند.')
    if status.get('state')=='outside_hours':st.info('خارج از ساعت معاملات تهران است؛ دریافت تازه بازار در جلسه بعد انجام می‌شود.')
    if status.get('warming_up') and status.get('state')=='running':st.info('پنجره‌های پنج و ده دقیقه در حال تکمیل‌اند؛ دریافت تازه به‌تنهایی به معنی صدور فرصت نیست.')
    if options.demo:st.warning('حالت نمایشی: تمام داده‌ها مصنوعی‌اند و اتصال زنده بازار انجام نمی‌شود.')
    if status.get('error'):st.warning('دریافت بازار ناموفق بوده است. داده ثبت‌شده به معنی فرصت زنده اکنون نیست؛ دسترسی TSETMC از میزبان ابری باید بررسی شود.')
    if show_advanced:
        from public_advanced import render_public_advanced
        try:data=advanced_data(str(settings.database_path),status['source'])
        except Exception:
            st.error('خواندن جدول‌های تحلیلی ابری ممکن نشد؛ بازخوانی بعدی دوباره تلاش می‌کند.')
            return
        render_public_advanced(data,status,settings)
        return
    try:data=public_data(str(settings.database_path),status['source'])
    except Exception:
        st.error('خواندن داده ابری ممکن نشد؛ بازخوانی بعدی دوباره تلاش می‌کند.')
        return
    render_opportunities(data,status,settings,settings.database_path,public=True)


render()
