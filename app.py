import gradio as gr
from google import genai
import json
import os
from datetime import datetime, timedelta, date
import time
from filelock import FileLock  # 🔒 File Sync ပြဿနာကို ဖြေရှင်းရန်

# 📂 အချက်အလက်များကို အသေမှတ်ထားမည့် JSON Database ဖိုင်အမည်
DB_FILE = "recap_users_db.json"
LOCK_FILE = "recap_users_db.json.lock"
lock = FileLock(LOCK_FILE)

# 🔑 စတင်အသုံးပြုချိန်တွင် ပါဝင်မည့် အခြေခံ အကောင့်များ
DEFAULT_DB = {
    "users": {
        "admin": {
            "password": "241212", # 👑 Admin အတွက် Password
            "role": "admin"
        },
        "user1": {
            "password": "456456", # 🆓 Free User အတွက် Password
            "role": "free"
        }
    },
    "ip_usage": {}  # IP တစ်ခုစီ၏ Usage ကို မှတ်သားရန်
}

# 🌐 Request မှ Client IP Address ကို ထုတ်ယူရန် Function
def get_client_ip(request: gr.Request):
    if request is None:
        return "127.0.0.1"
    x_forwarded_for = request.headers.get("x-forwarded-for")
    if x_forwarded_for:
        return x_forwarded_for.split(",")[0].strip()
    return request.client.host if request.client else "127.0.0.1"

# 🔄 Database ဖတ်သည့် စနစ် (Thread-safe with Lock)
def load_db():
    with lock:
        if not os.path.exists(DB_FILE):
            with open(DB_FILE, "w", encoding="utf-8") as f:
                json.dump(DEFAULT_DB, f, indent=4, ensure_ascii=False)
            return DEFAULT_DB
        try:
            with open(DB_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                # Structure မပြည့်စုံပါက အလိုအလျောက် ပြုပြင်ရန်
                if "users" not in data:
                    data = {"users": data, "ip_usage": {}}
                if "ip_usage" not in data:
                    data["ip_usage"] = {}
                return data
        except Exception:
            return DEFAULT_DB

# 💾 Database သိမ်းဆည်းသည့် စနစ် (Thread-safe with Lock)
def save_db(db_data):
    with lock:
        with open(DB_FILE, "w", encoding="utf-8") as f:
            json.dump(db_data, f, indent=4, ensure_ascii=False)

# 🌐 IP Limit စစ်ဆေးပေးသည့် Function
def check_and_update_ip_limit(ip_address, max_limit=2):
    db = load_db()
    today_str = str(date.today())
    ip_records = db.get("ip_usage", {})
    
    user_ip_data = ip_records.get(ip_address, {"count": 0, "last_date": today_str})
    
    # ရက်ပြောင်းသွားပါက Count ကို 0 သို့ Reset လုပ်မည်
    if user_ip_data.get("last_date") != today_str:
        user_ip_data = {"count": 0, "last_date": today_str}
        
    if user_ip_data["count"] >= max_limit:
        return False, f"🚫 သင့် Device/IP ({ip_address}) သည် ယနေ့အတွက် Free (၂) ကြိမ် အသုံးပြုခွင့် ပြည့်သွားပါပြီ။ မနက်ဖြန်မှ ထပ်မံသုံးစွဲပါ။"
        
    user_ip_data["count"] += 1
    ip_records[ip_address] = user_ip_data
    db["ip_usage"] = ip_records
    save_db(db)
    
    return True, f"OK ({user_ip_data['count']}/{max_limit})"

# 🔐 Login စစ်ဆေးပေးမည့် Function
def check_login(username, password):
    username = username.strip()
    password = password.strip()
    db = load_db()
    users = db.get("users", {})
    
    if username in users and users[username]["password"] == password:
        user_info = users[username]
        role = user_info["role"]
        
        if role == "member":
            expiry = datetime.strptime(user_info["expiry_date"], "%Y-%m-%d")
            if datetime.now() > expiry:
                return gr.update(visible=True), gr.update(visible=False), gr.update(visible=False), f"🚫 အသုံးပြုသူ '{username}' သည် သက်တမ်းကုန်ဆုံးသွားပါပြီ။"
            role_text = f"⭐ PAID MEMBER (သက်တမ်းကုန်ရက် - {user_info['expiry_date']})"
            return gr.update(visible=False), gr.update(visible=True), gr.update(visible=False), f"✅ အောင်မြင်စွာ ဝင်ရောက်ပြီးပါပြီ။ [{role_text}]"
        
        elif role == "admin":
            return gr.update(visible=False), gr.update(visible=True), gr.update(visible=True), "👑 မင်္ဂလာပါ ADMIN ကြီးဗျာ။ စနစ်တစ်ခုလုံးကို စီမံခန့်ခွဲနိုင်ပါပြီ။"
        
        elif role == "free":
            return gr.update(visible=False), gr.update(visible=True), gr.update(visible=False), "🆓 FREE USER အဖြစ် အောင်မြင်စွာ ဝင်ရောက်ပြီးပါပြီ။ (သင့် Device/IP အတွက် တစ်နေ့ ၂ ကြိမ် သုံးနိုင်သည်)"
            
    return gr.update(visible=True), gr.update(visible=False), gr.update(visible=False), "❌ Username သို့မဟုတ် Password မှားယွင်းနေပါသည်။"

# =====================================================================
# 🚀 MAIN VIDEO RECAP PROCESSOR
# =====================================================================
def process_video_recap(logged_in_user, video_path, movie_context, api_key, request: gr.Request, progress=gr.Progress(track_tqdm=True)):
    if not logged_in_user:
        return "🔒 ကျေးဇူးပြု၍ စနစ်အတွင်းသို့ အရင် Login ဝင်ပေးပါ။"
    if not api_key or api_key.strip() == "":
        return "⚠️ ကျေးဇူးပြု၍ သင်၏ Gemini API Key ကို အရင်ထည့်ပေးပါဗျာ။"
    if video_path is None:
        return "⚠️ ကျေးဇူးပြု၍ ဗီဒီယိုဖိုင်ကို ထည့်သွင်းပေးပါဗျာ။"

    db = load_db()
    users = db.get("users", {})
    if logged_in_user not in users:
        return "❌ အသုံးပြုသူ မရှိတော့ပါ။"
    
    user_info = users[logged_in_user]
    today_str = datetime.now().strftime("%Y-%m-%d")
    client_ip = get_client_ip(request)

    # 🛡️ LIMIT CHECK (Free Users use IP-based 2 Limit / Day)
    if user_info["role"] == "free":
        allowed, msg = check_and_update_ip_limit(client_ip, max_limit=2)
        if not allowed:
            return msg
    elif user_info["role"] == "member":
        if user_info.get("last_used_date") == today_str and user_info.get("usage_count", 0) >= 1:
            return "🚫 သင်သည် ယနေ့အတွက် ပြုလုပ်ခွင့် (၁) ကြိမ် ပြည့်သွားပါပြီ။ နောက်နေ့မှ ပြန်လည် စမ်းသပ်ပါရန်။"

    additional_context = ""
    if movie_context and movie_context.strip() != "":
        additional_context = f"\n[ဤဗီဒီယိုနှင့် ပတ်သက်သော အဓိက အချက်အလက်များ -\n{movie_context.strip()}]\n"

    try:
        progress(0.10, desc="📤 Gemini သို့ ဗီဒီယိုဖိုင်ကို တင်နေပါသည်...")
        client = genai.Client(api_key=api_key.strip())
        
        # ဗီဒီယိုဖိုင်ကို Gemini သို့ Upload တင်ခြင်း
        video_file = client.files.upload(file=video_path)

        # 🔄 ဗီဒီယိုဖိုင် 'ACTIVE' ဖြစ်လာသည်အထိ စောင့်ဆိုင်းမည့် Loop
        progress(0.30, desc="⏳ ဗီဒီယိုကို Google Server တွင် Processing လုပ်နေပါသည် ခဏစောင့်ပါ...")
        while video_file.state.name == "PROCESSING":
            time.sleep(5)  # ၅ စက္ကန့်တစ်ကြိမ် စစ်မည်
            video_file = client.files.get(name=video_file.name)
            
        if video_file.state.name == "FAILED":
            return "❌ Error: ဗီဒီယိုဖိုင် Processing လုပ်ရာတွင် အမှားအယွင်း ဖြစ်သွားပါသည်။"

        progress(0.60, desc="⚡ Gemini AI ကနေ ဗီဒီယိုကို လေ့လာပြီး Script ရေးသားနေပါသည်...")
        
        script_prompt = (
            f"မင်းက ရုပ်ရှင်နှင့် ဗီဒီယိုများကို Recap လုပ်တဲ့ Professional Content Creator တစ်ယောက် ဖြစ်တယ်။ "
            f"ပေးထားသော ဗီဒီယိုဖိုင်ကို အစ-အလယ်-အဆုံး ဇာတ်သိမ်းပိုင်းအထိ ပြီးပြည့်စုံစွာ ပါဝင်သော မြန်မာလို Video Recap Script တစ်ခုကို ရေးပေးပါ။"
            f"{additional_context}\n\n"
            f"သတ်မှတ်ချက်များ (မဖြစ်မနေလိုက်နာရန်) -\n"
            f"၁။ ⚠️ အရေးကြီးဆုံးအချက် - ပေးထားသော ဗီဒီယို၏ အကြောင်းအရာ အပြည့်အစုံကို ဇာတ်သိမ်းပိုင်းအထိ မဖြစ်မနေ ထည့်သွင်းရမည်။ လမ်းတစ်ဝက်တွင် စာသားဖြတ်တောက်ပြီး ပရိသတ်ကို မျှော်ခိုင်းထားခြင်းမျိုး လုံးဝ (လုံးဝ) မလုပ်ရပါ။ တစ်ပုဒ်လုံး အပြီးသတ်ပေးရမည်။\n"
            f"၂။ စကားပြောဟန်က ပရိသတ်ကို ဆွဲဆောင်မှုရှိပြီး ဇာတ်ရှိန်တက်အောင် စိတ်လှုပ်ရှားစရာ အပြည့်ဖြစ်ရမယ်။ စာအုပ်ဖတ်ပြသလိုမျိုး လုံးဝ မလုပ်ပါနဲ့။\n"
            f"၃။ ဗီဒီယိုထဲပါဝင်သော ဇာတ်လမ်း သို့မဟုတ် အကြောင်းအရာများ အားလုံး ပါဝင်အောင် မျှတစွာ ရေးသားပေးပါ။\n"
            f"၄။ Creator Tips တွေ၊ ဇာတ်ကွက်ဖော်ပြချက်တွေ (ဥပမာ- Visual: ...) လုံးဝ ထည့်မပေးပါနဲ့။ နောက်ခံစကားပြော (Voiceover) အတွက် မြန်မာလို စကားပြောစာသား သီးသန့်ကိုပဲ ချရေးပေးရပါမယ်။"
        )

        response = client.models.generate_content(
            model='gemini-2.5-flash',
            contents=[video_file, script_prompt]
        )
        burmese_script = response.text

        # 💾 Paid Member ဖြစ်ပါက Member Usage Count ကို မှတ်မည်
        if user_info["role"] == "member":
            db = load_db()
            db["users"][logged_in_user]["last_used_date"] = today_str
            db["users"][logged_in_user]["usage_count"] = 1
            save_db(db)

        return burmese_script

    except Exception as e:
        return f"❌ Error တက်သွားပါတယ်- {str(e)}"

# 👑 [ADMIN FEATURE]: Member သစ်ထည့်ခြင်း
def admin_add_member(new_username, new_password):
    new_username = new_username.strip()
    new_password = new_password.strip()
    if not new_username or not new_password:
        return "❌ Username နှင့် Password အားလုံး ရိုက်ထည့်ပေးပါ။", get_members_table()
    
    db = load_db()
    users = db.get("users", {})
    if new_username in users:
        return f"❌ အသုံးပြုသူနာမည် '{new_username}' သည် ရှိနှင့်ပြီးသား ဖြစ်နေသည်။", get_members_table()
    
    expiry_date = (datetime.now() + timedelta(days=30)).strftime("%Y-%m-%d")
    users[new_username] = {
        "password": new_password,
        "role": "member",
        "expiry_date": expiry_date,
        "last_used_date": "",
        "usage_count": 0
    }
    db["users"] = users
    save_db(db)
    return f"✅ Paid Member '{new_username}' အား (၁) လ သက်တမ်းဖြင့် အောင်မြင်စွာ တည်ဆောက်ပြီးပါပြီ။", get_members_table()

# 👑 [ADMIN FEATURE]: Member အား ပြန်ဖျက်ခြင်း ခလုတ်
def admin_delete_member(username_to_delete):
    username_to_delete = username_to_delete.strip()
    if not username_to_delete:
        return "❌ ကျေးဇူးပြု၍ ဖျက်လိုသော Username ကို ရိုက်ထည့်ပါ။", get_members_table()
    
    db = load_db()
    users = db.get("users", {})
    if username_to_delete in users:
        if users[username_to_delete]["role"] == "member":
            del users[username_to_delete]
            db["users"] = users
            save_db(db)
            return f"🗑️ Paid Member '{username_to_delete}' အား စနစ်ထဲမှ အပြီးဖျက်လိုက်ပါပြီ။", get_members_table()
        else:
            return "❌ Admin သို့မဟုတ် Free User အကောင့်ကို ဖျက်၍မရပါ။", get_members_table()
    return f"❌ အသုံးပြုသူ '{username_to_delete}' ကို ရှာမတွေ့ပါ။", get_members_table()

# 👑 [ADMIN FEATURE]: Member ဇယားထုတ်ပေးခြင်း
def get_members_table():
    db = load_db()
    users = db.get("users", {})
    table_data = []
    for user, data in users.items():
        if data["role"] == "member":
            table_data.append([user, data["password"], data["expiry_date"], data.get("last_used_date", "မရှိသေး"), "ပြည့်" if data.get("usage_count",0)>=1 else "ကျန်"])
    return table_data

# =====================================================================
# 🎨 GRADIO UI DESIGN WITH SECURITY & QUEUE SYSTEM
# =====================================================================
with gr.Blocks(title="Smart Video Auto Recap Pro") as demo:
    current_logged_user = gr.State(value="")
    
    gr.Markdown("# ✨ Smart Video Auto Recap Pro (v 2.0) ✨")
    gr.Markdown("🛡️ Secure Account Control & Video to Script AI Generator")
    
    status_output = gr.Textbox(label="ℹ️ Login Status", value="🔒 ကျေးဇူးပြု၍ စနစ်အတွင်းသို့ အရင်ဝင်ရောက်ပေးပါ။", interactive=False)
    
    # 1. 🔐 LOGIN BOX
    with gr.Group() as login_box:
        gr.Markdown("### 🔐 အကောင့်ဝင်ရန်")
        username_input = gr.Textbox(label="Username", placeholder="👤 Username ရိုက်ထည့်ပါ")
        password_input = gr.Textbox(label="Password", placeholder="🔑 Password ရိုက်ထည့်ပါ", type="password")
        login_btn = gr.Button("Login ဝင်မည်", variant="primary")
        
    # 2. 👑 ADMIN CONTROL PANEL
    with gr.Group(visible=False) as admin_panel:
        gr.Markdown("## 👑 Admin Control Panel (Member Management)")
        with gr.Row():
            with gr.Column():
                gr.Markdown("### ➕ Member အသစ် ထည့်ရန်")
                new_user_in = gr.Textbox(label="Member သစ်၏ Username", placeholder="ဥပမာ - member_mgmg")
                new_pass_in = gr.Textbox(label="Member သစ်၏ Password", placeholder="ဥပမာ - mgmg123")
                add_member_btn = gr.Button("➕ Paid Member အသစ် ဆောက်မည် (၁ လ သက်တမ်း)", variant="secondary")
                
                gr.Markdown("---")
                gr.Markdown("### 🗑️ Member အား ပြန်ဖျက်ရန်")
                delete_user_in = gr.Textbox(label="ဖျက်လိုသော Username ကို ရိုက်ထည့်ပါ", placeholder="ဥပမာ - member_mgmg")
                delete_member_btn = gr.Button("🗑️ Member အား စနစ်ထဲမှ ဖျက်မည်", variant="stop")
                admin_action_status = gr.Textbox(label="📊 လုပ်ဆောင်မှု အခြေအနေပြချက်", interactive=False)
                
            with gr.Column():
                gr.Markdown("### 👥 လက်ရှိ Paid Members များစာရင်း")
                members_table = gr.Dataframe(
                    headers=["Username", "Password", "Expiry Date", "Last Used Date", "Today Limit"],
                    datatype=["str", "str", "str", "str", "str"],
                    value=get_members_table()
                )

    # 3. 🎬 MAIN RECAP STUDIO BOX
    with gr.Group(visible=False) as main_studio_box:
        with gr.Row():
            with gr.Column():
                gr.Markdown("### ⚙️ Video Recap Configurations")
                api_key_input = gr.Textbox(label="🔑 သင်၏ Gemini API Key", placeholder="AI Studio Key ထည့်ရန်", type="password")
                
                video_input = gr.Video(label="🎬 ရုပ်ရှင် သို့မဟုတ် ဗီဒီယိုဖိုင် တင်ရန်")
                
                movie_context_input = gr.Textbox(
                    label="📝 ဗီဒီယိုနှင့် ပတ်သက်သည့် အကျဉ်းချုပ် သို့မဟုတ် အချက်အလက် (Optional)",
                    placeholder="ပိုမိုတိကျစေရန် အချက်အလက်များကို ထည့်ပေးနိုင်ပါသည်။",
                    lines=3
                )
                submit_btn = gr.Button("🚀 Video မှ Script စတင်ထုတ်မည်", variant="primary")
                
            with gr.Column():
                gr.Markdown("### 📝 ထွက်ပေါ်လာသော ရလဒ်")
                output_script = gr.Textbox(label="📝 ထွက်လာသည့် မြန်မာလို Script", interactive=False, lines=18)

    # 🔗 Login လုပ်ဆောင်ချက် ချိတ်ဆက်ခြင်း
    def login_pipeline(u, p):
        box_vis, studio_vis, admin_vis, msg = check_login(u, p)
        logged_user = u.strip() if "❌" not in msg and "🚫" not in msg else ""
        return box_vis, studio_vis, admin_vis, msg, logged_user

    login_btn.click(
        fn=login_pipeline,
        inputs=[username_input, password_input],
        outputs=[login_box, main_studio_box, admin_panel, status_output, current_logged_user]
    )

    # 🔗 Video Script ထုတ်လုပ်ခြင်း ခလုတ်ချိတ်ဆက်ခြင်း (gr.Request ပါဝင်လာပါသည်)
    submit_btn.click(
        fn=process_video_recap,
        inputs=[current_logged_user, video_input, movie_context_input, api_key_input],
        outputs=[output_script]
    )

    # 🔗 Admin Add Member
    add_member_btn.click(
        fn=admin_add_member,
        inputs=[new_user_in, new_pass_in],
        outputs=[admin_action_status, members_table]
    )

    # 🔗 Admin Delete Member
    delete_member_btn.click(
        fn=admin_delete_member,
        inputs=[delete_user_in],
        outputs=[admin_action_status, members_table]
    )

# =====================================================================
# 🚦 QUEUE SYSTEM CONFIGURATION
# =====================================================================
if __name__ == "__main__":
    demo.queue(default_concurrency_limit=2)
    demo.launch()