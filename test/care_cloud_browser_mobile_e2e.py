#!/usr/bin/env python3
"""Host-independent Desktop Chrome + Mobile/WeChat web-view automated E2E regression suite.

Exercises real browser interactions against an isolated synthetic sandbox:
- Desktop Chromium (1440x900): SMS login, per-phone resend cooldown, applicant submission &
  styled buttons, Super-Admin zero-409 startup, hospital knowledge close button, platform
  management textarea styling, usage dashboard, retained-history detail reader (200 OK),
  Doctor intake/legacy history/expert review/truncation guard/active stop/native tool call,
  queue failure auto-clearing after newer completion, and compact plan review checkboxes.
- Mobile & WeChat Mini-Program web-view viewports (390x844, 360x780, soft-keyboard 390x440)
  on both Chromium Mobile and WebKit (iOS WKWebView engine): drawer navigation, follow-up
  feedback recording, zero horizontal overflow, single-line ellipsized subtitle, and visible
  on-screen chat composer when the virtual keyboard shrinks viewport height to 440px.
- Expert OAuth consent screen (/care/expert-connect): Chinese title and non-nested <main>.
"""
import argparse
from datetime import datetime, timedelta
import json
from pathlib import Path
import shutil
from playwright.sync_api import Page, sync_playwright


def login_with_phone(page: Page, base_url: str, mobile: str, code: str) -> None:
    page.goto(f'{base_url}/auth?state=logout&redirect=%2Fcare', wait_until='domcontentloaded')
    page.get_by_role('heading', name='登录岐元中医智能体').wait_for(timeout=30000)
    page.get_by_label('手机号', exact=True).fill(mobile)
    page.get_by_label('验证码', exact=True).fill(code)
    page.get_by_role('button', name='登录', exact=True).click()
    page.wait_for_url('**/care**', timeout=60000)


def chat_composer(page: Page):
    return page.locator(
        '[id^="note-chat-input-"][contenteditable="true"], textarea[id^="note-chat-input-"], #chat-input'
    ).first


def send_chat_prompt(page: Page, text: str) -> None:
    composer = chat_composer(page)
    composer.wait_for(state='visible', timeout=45000)
    composer.click()
    page.keyboard.type(text)
    send_btn = page.locator('[id$="send-message-button"]').first
    if send_btn.count() and send_btn.is_visible():
        send_btn.click()
    else:
        page.keyboard.press('Enter')


def assert_no_horizontal_overflow(page: Page, label: str) -> None:
    metrics = page.evaluate(
        '() => ({ scrollWidth: document.documentElement.scrollWidth, innerWidth: window.innerWidth })'
    )
    assert metrics['scrollWidth'] <= metrics['innerWidth'] + 1, (
        f'Horizontal overflow on {label}: {metrics}'
    )


def run_suite(base_url: str, manifest: dict, output_dir: Path) -> dict:
    output_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
    sms_code = manifest['sms_test_code']
    accounts = manifest['accounts']
    summary = {'checks': [], 'page_errors': []}

    def record(name: str, details: dict | None = None) -> None:
        entry = {'name': name, 'status': 'passed'}
        if details:
            entry['details'] = details
        summary['checks'].append(entry)
        print(f'[PASS] {name}', flush=True)

    chrome_binary = shutil.which('google-chrome') or shutil.which('chromium')

    with sync_playwright() as pw:
        launch_kwargs = {'headless': True}
        if chrome_binary:
            launch_kwargs['executable_path'] = chrome_binary
        browser = pw.chromium.launch(**launch_kwargs)

        try:
            # 1. Desktop Chrome: Auth title, per-phone cooldown, and styled applicant workflow
            ctx_desktop = browser.new_context(viewport={'width': 1440, 'height': 900})
            page = ctx_desktop.new_page()
            page.on('pageerror', lambda err: summary['page_errors'].append(f'desktop:{err}'))

            page.goto(f'{base_url}/auth', wait_until='networkidle')
            page.get_by_role('heading', name='登录岐元中医智能体').wait_for(timeout=15000)
            assert '岐元中医智能体' in page.title(), f'Unexpected /auth title: {page.title()}'

            applicant_mobile = accounts['unregistered_applicant']['mobile']
            admin_mobile = accounts['admin']['mobile']
            mobile_input = page.get_by_label('手机号', exact=True)
            mobile_input.fill(applicant_mobile)
            page.get_by_role('button', name='获取验证码', exact=True).click()
            page.get_by_role('button', name='秒后重发', exact=False).wait_for(timeout=10000)
            assert page.get_by_role('button', name='秒后重发', exact=False).is_disabled()

            # Switching to a different valid phone number must NOT stay locked by previous phone's timer
            mobile_input.fill(admin_mobile)
            resend_switched = page.get_by_role('button', name='获取验证码', exact=True)
            resend_switched.wait_for(timeout=5000)
            assert resend_switched.is_enabled(), 'Per-phone SMS cooldown regression: new phone number remained disabled'

            # Switch back to applicant phone -> timer for applicant phone is still active, complete application
            mobile_input.fill(applicant_mobile)
            assert page.get_by_role('button', name='秒后重发', exact=False).is_disabled()
            page.get_by_label('验证码', exact=True).fill(sms_code)
            page.get_by_role('button', name='登录', exact=True).click()

            submit_apply = page.get_by_role('button', name='提交专业账号申请', exact=True)
            submit_apply.wait_for(timeout=10000)
            apply_style = submit_apply.evaluate(
                'el => ({ bg: getComputedStyle(el).backgroundColor, h: el.getBoundingClientRect().height })'
            )
            assert apply_style['bg'] == 'rgb(35, 93, 73)' and apply_style['h'] >= 44, (
                f'Applicant submit button unstyled: {apply_style}'
            )
            page.get_by_label('姓名', exact=True).fill('赵申请医师（合成）')
            page.get_by_label('所属机构', exact=True).fill('岐元示范社区卫生服务中心')
            page.get_by_label('科室或岗位', exact=True).fill('治未病科')
            page.screenshot(path=str(output_dir / '01-desktop-applicant-form.png'))
            submit_apply.click()

            page.get_by_role('heading', name='申请待审核').wait_for(timeout=10000)
            back_btn = page.get_by_role('button', name='返回手机号登录', exact=True)
            assert back_btn.bounding_box()['height'] >= 42, 'Pending stage return button unstyled'
            back_btn.click()
            record('desktop_auth_per_phone_cooldown_and_applicant_styles', apply_style)

            # 2. Desktop Chrome: Super-Admin zero-409 startup, hospital knowledge close button,
            #    platform management textarea border, usage dashboard, and retained-history detail reader
            api_409_urls = []
            api_500_urls = []

            def track_response(resp):
                if '/api/' in resp.url:
                    if resp.status == 409:
                        api_409_urls.append(resp.url)
                    elif resp.status >= 500:
                        api_500_urls.append(f'{resp.status}:{resp.url}')

            page.on('response', track_response)
            login_with_phone(page, base_url, admin_mobile, sms_code)
            page.wait_for_url('**/care**', timeout=20000)
            page.get_by_role('heading', name='客户目录', exact=True).wait_for(timeout=15000)
            page.wait_for_timeout(800)
            assert not api_409_urls, f'Multi-hospital startup 409 regression: {api_409_urls}'

            # Open & close Hospital Knowledge via explicit header close button
            page.get_by_role('button', name='医院说明与经验', exact=True).click()
            hk_close = page.locator('.hospital-knowledge .close-button')
            hk_close.wait_for(state='visible', timeout=10000)
            hk_close.click()
            hk_close.wait_for(state='hidden', timeout=10000)

            # Platform management (/care/manage)
            page.get_by_role('link', name='平台管理 · 全部机构与账号').click()
            page.wait_for_url('**/care/manage**', timeout=15000)
            page.get_by_role('heading', name='验收与管理入口').wait_for(timeout=15000)

            page.get_by_role('button', name='账号审核与权限', exact=True).click()
            review_btn = page.get_by_role('button', name='审核与分配').first
            review_btn.wait_for(timeout=10000)
            review_btn.click()
            editor = page.get_by_role('dialog', name='编辑账号权限')
            editor.wait_for(timeout=10000)
            ta_border = editor.locator('textarea').evaluate('el => getComputedStyle(el).borderTopWidth')
            assert ta_border == '1px', f'Management textarea missing border: {ta_border}'
            editor.locator('select').select_option('approved')
            editor.locator('fieldset input[type="checkbox"]').first.check()
            editor.locator('textarea').fill('云端自动化回归核验通过（纯虚构测试）')
            editor.get_by_role('button', name='保存账号与权限').click()
            editor.wait_for(state='hidden', timeout=10000)

            # Retained history detail reader (must return 200 OK, zero 500)
            page.get_by_role('button', name='受限历史存档', exact=True).click()
            page.get_by_text('合成早期归档记录·甲（归属待核）').wait_for(timeout=10000)
            page.locator('.retained .row').filter(has_text='合成早期归档记录·甲').get_by_role('button', name='查看').click()
            retained_dialog = page.get_by_role('dialog', name='历史档案详情')
            retained_dialog.wait_for(state='visible', timeout=10000)
            assert '受限历史存档，仅超级管理员可见' in retained_dialog.inner_text()
            page.screenshot(path=str(output_dir / '02-desktop-retained-history-detail.png'))
            retained_dialog.get_by_role('button', name='关闭', exact=True).click()
            retained_dialog.wait_for(state='hidden', timeout=10000)

            page.get_by_role('button', name='用量与成本', exact=True).click()
            page.get_by_role('heading', name='机构用量与成本').wait_for(timeout=10000)
            assert not api_500_urls, f'Unexpected 500 API responses during admin flow: {api_500_urls}'
            record('desktop_admin_zero_409_manage_textarea_and_retained_history')
            ctx_desktop.close()

            # 3. Desktop Chrome: Doctor clinical loop, cutoff guard, active stop, native tool call,
            #    queue failure auto-clear, and compact checkbox dimensions
            ctx_doc = browser.new_context(viewport={'width': 1440, 'height': 900})
            doc_page = ctx_doc.new_page()
            doc_page.on('pageerror', lambda err: summary['page_errors'].append(f'doctor:{err}'))
            login_with_phone(doc_page, base_url, accounts['doctor']['mobile'], sms_code)
            doc_page.wait_for_url('**/care**', timeout=20000)
            doc_page.get_by_role('heading', name='客户目录', exact=True).wait_for(timeout=15000)

            org_options = doc_page.get_by_role('combobox', name='当前所属机构').locator('option').count()
            assert org_options == 1, f'Cross-hospital isolation breach: doctor saw {org_options} institutions'

            doc_page.locator('.resident-row').filter(has_text='虚构迁入客户·张先生').click()
            chat_composer(doc_page).wait_for(state='visible', timeout=60000)

            # 3a. Truncation guard (finish_reason=length) renders partial output without exposing review/adopt action
            send_chat_prompt(doc_page, 'SYNTH_STREAM_CUTOFF 请测试输出长度截断保护')
            doc_page.get_by_text('截断测试').first.wait_for(timeout=20000)
            doc_page.wait_for_timeout(600)
            assert doc_page.get_by_role('button', name='审阅本轮回复', exact=True).count() == 0, (
                'Truncated reply must never expose review/adopt button'
            )

            # 3b. Active stop interrupts mid-stream
            send_chat_prompt(doc_page, 'SYNTH_STREAM_HOLD 请慢速输出以便测试主动停止')
            stop_queue_btn = doc_page.locator('.care-queue').get_by_role('button', name='停止本次请求')
            stop_queue_btn.wait_for(state='visible', timeout=15000)
            stop_queue_btn.click()
            doc_page.locator('.care-queue .queue-row').wait_for(state='hidden', timeout=15000)

            # 3c. Upstream error triggers .care-queue failure banner
            send_chat_prompt(doc_page, 'SYNTH_STREAM_ERROR 请测试异常中断状态提示')
            failure_banner = doc_page.locator('.care-queue .failure')
            failure_banner.filter(has_text='本次生成未完成').wait_for(timeout=20000)

            # 3d. Native tool call succeeds AND clears superseded .care-queue failure banner
            send_chat_prompt(doc_page, 'SYNTH_STREAM_TOOL_HISTORY 请对照迁入历史档案梳理本次康养候选')
            doc_page.get_by_text('结合原生历史工具读取结果的综合方案').first.wait_for(timeout=25000)
            doc_page.wait_for_function(
                "() => document.querySelectorAll('.care-queue .failure').length === 0",
                timeout=15000,
            )

            # 3e. Generate full wellness plan -> wait for stream completion -> verify compact checkbox & adopt
            doc_page.get_by_role('button', name='生成完整方案', exact=True).click()
            doc_page.get_by_text('可执行康养安排候选（待医生审阅采用）').first.wait_for(timeout=30000)
            plan_btn = doc_page.get_by_role('button', name='方案与跟进', exact=True)
            plan_btn.wait_for(state='visible', timeout=20000)
            plan_btn.click()

            care_modal = doc_page.get_by_role('dialog', name='中医辅助')
            care_modal.wait_for(state='visible', timeout=10000)
            checkbox = care_modal.locator('input[type="checkbox"]').first
            cb_box = checkbox.bounding_box()
            assert cb_box and cb_box['width'] <= 24 and cb_box['height'] <= 24, (
                f'CareCompanion checkbox stretched regression: {cb_box}'
            )
            due_str = (datetime.now() + timedelta(days=3)).strftime('%Y-%m-%dT10:00')
            care_modal.get_by_label('下次跟进时间').fill(due_str)
            care_modal.get_by_label('到时需要问什么').fill('核实睡前足浴与中午停饮咖啡执行情况（纯虚构测试）。')
            checkbox.check()
            doc_page.screenshot(path=str(output_dir / '03-desktop-plan-review-checkbox.png'))
            care_modal.get_by_role('button', name='采用并安排跟进', exact=True).click()
            care_modal.wait_for(state='hidden', timeout=15000)
            record('desktop_doctor_stream_stop_cutoff_tool_checkbox_and_adopt', {'checkbox_box': cb_box})
            ctx_doc.close()

            # 4. Mobile & WeChat Mini-Program web-view simulation (390x844, 360x780, soft-keyboard 390x440)
            ctx_mobile = browser.new_context(
                viewport={'width': 390, 'height': 844},
                is_mobile=True,
                has_touch=True,
                user_agent=(
                    'Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) '
                    'AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 MicroMessenger/8.0.50 NetType/WIFI Language/zh_CN'
                ),
            )
            mob_page = ctx_mobile.new_page()
            mob_page.on('pageerror', lambda err: summary['page_errors'].append(f'mobile:{err}'))
            login_with_phone(mob_page, base_url, accounts['nurse']['mobile'], sms_code)
            mob_page.wait_for_url('**/care**', timeout=20000)
            assert_no_horizontal_overflow(mob_page, 'mobile-390x844-welcome')

            mob_page.get_by_role('button', name='打开客户目录').click()
            mob_page.locator('.resident-row').filter(has_text='虚构迁入客户·张先生').click()
            chat_composer(mob_page).wait_for(state='visible', timeout=30000)
            assert_no_horizontal_overflow(mob_page, 'mobile-390x844-archive')

            # Record nurse follow-up execution feedback on mobile
            followup_trigger = mob_page.locator('.companion .task-link, .companion button.emphasis').first
            followup_trigger.wait_for(state='visible', timeout=15000)
            followup_trigger.click()
            mob_modal = mob_page.get_by_role('dialog', name='中医辅助')
            mob_modal.wait_for(state='visible', timeout=10000)
            mob_modal.get_by_label('实际执行和变化').fill('客户连续两晚执行温水足浴，夜醒由2次减至1次（纯虚构随访反馈）。')
            mob_modal.get_by_role('button', name='保存反馈').click()
            mob_modal.wait_for(state='hidden', timeout=15000)

            # Narrow Android / WeChat viewport (360x780): no horizontal overflow & single-line subtitle
            mob_page.set_viewport_size({'width': 360, 'height': 780})
            mob_page.wait_for_timeout(300)
            assert_no_horizontal_overflow(mob_page, 'mobile-360x780-archive')
            subtitle_box = mob_page.locator('.conversation-title p').bounding_box()
            assert subtitle_box and subtitle_box['height'] <= 26, (
                f'Mobile subtitle wrapped onto multiple lines at 360px: {subtitle_box}'
            )
            mob_page.screenshot(path=str(output_dir / '04-mobile-360x780-wechat.png'))

            # Virtual-keyboard open viewport (390x440): header + companion compacted & composer visible!
            mob_page.set_viewport_size({'width': 390, 'height': 440})
            mob_page.wait_for_timeout(350)
            header_box = mob_page.locator('.workspace-header').bounding_box()
            comp_box = mob_page.locator('.companion').bounding_box()
            composer_box = chat_composer(mob_page).bounding_box()
            chrome_top_total = (header_box['height'] if header_box else 0) + (comp_box['height'] if comp_box else 0)
            assert chrome_top_total <= 125, (
                f'Short-viewport top chrome too tall at 390x440: {chrome_top_total}px (header={header_box}, companion={comp_box})'
            )
            assert composer_box and composer_box['y'] >= 0 and (composer_box['y'] + composer_box['height']) <= 440, (
                f'Chat composer pushed off-screen at 390x440 soft-keyboard viewport: {composer_box}'
            )
            mob_page.screenshot(path=str(output_dir / '05-mobile-390x440-soft-keyboard.png'))
            record(
                'mobile_wechat_390x844_360x780_and_390x440_soft_keyboard',
                {
                    'top_chrome_height_at_440': round(chrome_top_total, 1),
                    'composer_bottom_at_440': round(composer_box['y'] + composer_box['height'], 1),
                },
            )
            ctx_mobile.close()

            # 5. Expert OAuth consent page (/care/expert-connect): Chinese title & non-nested <main>
            ctx_exp = browser.new_context(viewport={'width': 390, 'height': 844})
            exp_page = ctx_exp.new_page()
            exp_page.on('pageerror', lambda err: summary['page_errors'].append(f'expert:{err}'))
            login_with_phone(exp_page, base_url, accounts['expert']['mobile'], sms_code)
            exp_page.wait_for_url('**/care**', timeout=20000)
            exp_page.goto(
                f'{base_url}/care/expert-connect?scope=expert%3Aread+expert%3Awrite+expert%3Apush',
                wait_until='domcontentloaded',
            )
            exp_page.get_by_role('heading', name='连接专家复核').wait_for(timeout=15000)
            assert exp_page.title() == '连接专家复核 · 岐元中医智能体', (
                f'Unexpected expert-connect title: {exp_page.title()}'
            )
            nested_mains = exp_page.evaluate("() => document.querySelectorAll('main main').length")
            assert nested_mains == 0, f'Nested <main> elements found on expert-connect: {nested_mains}'
            record('expert_connect_title_and_non_nested_main')
            ctx_exp.close()
            # 6. WeChat Mini-Program <web-view> deep-link contract (/care?hospital=<id>&resident=<id>)
            #    Matches mobile/wechat-shell/pages/workspace/index.js deep-link entry on compact 375x667 & 390x440
            ctx_wx = browser.new_context(
                viewport={'width': 375, 'height': 667},
                is_mobile=True,
                has_touch=True,
                user_agent=(
                    'Mozilla/5.0 (Linux; Android 14; Pixel 7 Build/UQ1A.240205.002; wv) '
                    'AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/122.0.6261.119 '
                    'Mobile Safari/537.36 XWEB/1220099 MMWEBSDK/20240404 MicroMessenger/8.0.50.2701 '
                    'miniProgram/wx-qiyuan-care'
                ),
            )
            wx_page = ctx_wx.new_page()
            wx_page.on('pageerror', lambda err: summary['page_errors'].append(f'wechat_shell:{err}'))
            login_with_phone(wx_page, base_url, accounts['doctor']['mobile'], sms_code)
            deep_url = (
                f"{base_url}/care?hospital={manifest['hospitals']['A']}"
                f"&resident={manifest['residents']['legacy_zhang']}"
            )
            wx_page.goto(deep_url, wait_until='domcontentloaded')
            chat_composer(wx_page).wait_for(state='visible', timeout=30000)
            assert_no_horizontal_overflow(wx_page, 'wechat-deeplink-375x667')
            wx_page.set_viewport_size({'width': 375, 'height': 430})
            wx_page.wait_for_timeout(350)
            wx_composer = chat_composer(wx_page).bounding_box()
            assert wx_composer and (wx_composer['y'] + wx_composer['height']) <= 430, (
                f'WeChat miniProgram web-view composer off-screen at 375x430: {wx_composer}'
            )
            wx_page.screenshot(path=str(output_dir / '06-wechat-miniprogram-deeplink-375x430.png'))
            record(
                'wechat_miniprogram_deeplink_375x667_and_375x430_soft_keyboard',
                {'composer_bottom_at_430': round(wx_composer['y'] + wx_composer['height'], 1)},
            )
            ctx_wx.close()

            # 7. Widescreen Desktop (1920x1080): Brand-new archive ("合成新客·果果") 3-step intake
            #    field alignment, post-intake column alignment (.companion / .workflow-inline / composer),
            #    stale creation banner auto-clear, and automatic proactive TCM follow-up questioning!
            ctx_wide = browser.new_context(viewport={'width': 1920, 'height': 1080})
            wide_page = ctx_wide.new_page()
            wide_page.on('pageerror', lambda err: summary['page_errors'].append(f'widescreen:{err}'))
            login_with_phone(wide_page, base_url, accounts['doctor']['mobile'], sms_code)
            wide_page.wait_for_url('**/care**', timeout=20000)

            wide_page.get_by_role('button', name='新建档案').first.click()
            create_dialog = wide_page.get_by_role('dialog', name='新建档案')
            create_dialog.wait_for(state='visible', timeout=10000)
            create_dialog.get_by_label('姓名', exact=True).fill('合成新客·果果')
            create_dialog.get_by_role('button', name='查重并建档', exact=True).click()

            intake_card = wide_page.locator('.intake-card')
            intake_card.wait_for(state='visible', timeout=20000)

            # Verify Step 1 paired inputs share identical vertical baseline and residence spans full width
            sex_select = intake_card.locator('[data-key="profile.sex"] > select')
            birth_input = intake_card.locator('[data-key="profile.birth_date"] .birth-date-control input').first
            res_field = intake_card.locator('[data-key="profile.current_residence"]')
            fields_grid = intake_card.locator('.fields').first
            sex_box = sex_select.bounding_box()
            birth_box = birth_input.bounding_box()
            res_box = res_field.bounding_box()
            grid_box = fields_grid.bounding_box()
            assert sex_box and birth_box and abs(sex_box['y'] - birth_box['y']) <= 2.5, (
                f'Step 1 paired inputs misaligned vertically: sex={sex_box}, birth={birth_box}'
            )
            assert res_box and grid_box and res_box['width'] >= grid_box['width'] * 0.95, (
                f'Residence field did not span full 2-column grid width: res={res_box}, grid={grid_box}'
            )

            sex_select.select_option('female')
            birth_input.fill('1992-08-18')
            intake_card.locator('[data-key="profile.calendar_type"] > select').select_option('solar')
            intake_card.get_by_role('combobox', name='常居地省／直辖市', exact=True).select_option(label='山东省')
            intake_card.get_by_role('combobox', name='常居地市', exact=True).select_option(label='滨州市')
            intake_card.get_by_role('combobox', name='常居地区／县', exact=True).select_option(label='博兴县')
            wide_page.screenshot(path=str(output_dir / '07a-widescreen-intake-step1-aligned.png'))
            intake_card.get_by_role('button', name='保存并继续', exact=True).click()

            # Step 2: Chief complaint & safety screening
            chief_ta = intake_card.locator('[data-key="chief_complaint.1"] textarea')
            chief_ta.wait_for(state='visible', timeout=15000)
            chief_ta.fill('近两周入睡较慢、多梦易醒，希望调理睡眠节律（纯虚构测试）。')
            intake_card.get_by_role('button', name='以上情况均无', exact=True).click()
            intake_card.get_by_role('button', name='保存并继续', exact=True).click()

            # Step 3: Complete first-time collection -> must auto-trigger proactive TCM follow-up!
            finish_btn = intake_card.get_by_role('button', name='完成本次采集', exact=True)
            finish_btn.wait_for(state='visible', timeout=15000)
            finish_btn.click()

            # Stale '已建档，可以开始记录。' top banner must auto-dismiss
            wide_page.wait_for_function(
                "() => !Array.from(document.querySelectorAll('.notice')).some(n => n.textContent.includes('已建档，可以开始记录'))",
                timeout=10000,
            )
            # Proactive TCM follow-up question must stream automatically without user typing anything!
            wide_page.get_by_text('为进一步辅助辨证，请补充：近两周通常几点上床').first.wait_for(timeout=20000)
            wide_page.locator('.companion button:has-text("整理本次记录"):not([disabled])').wait_for(
                state='visible', timeout=15000
            )

            # Brand-new archive must NOT show a bogus '历史诊断与方案' button or leftover '开始问诊引导'
            assert wide_page.locator('.companion').get_by_role('button', name='历史诊断与方案').count() == 0, (
                'Brand-new archive should not display 历史诊断与方案 button when no legacy archives exist'
            )
            assert wide_page.locator('.companion').get_by_role('button', name='开始问诊引导').count() == 0, (
                'Auto-guided archive should not display 开始问诊引导 after first guidance turn streamed'
            )
            assert wide_page.locator('.companion').get_by_role('button', name='审阅本轮回复').count() == 0, (
                'Short diagnostic follow-up question should not display 审阅本轮回复 plan adoption button'
            )

            # Verify strict column alignment at 1920x1080 across .companion and .workflow-inline
            wide_comp = wide_page.locator('.companion').bounding_box()
            wide_wf = wide_page.locator('.workflow-inline').bounding_box()
            assert wide_comp and wide_wf, f'Missing companion or workflow-inline box: {wide_comp}, {wide_wf}'
            assert abs(wide_comp['x'] - wide_wf['x']) <= 2 and abs(wide_comp['width'] - wide_wf['width']) <= 2, (
                f'Post-intake column alignment mismatch between companion and workflow-inline: comp={wide_comp}, wf={wide_wf}'
            )
            assert wide_wf['x'] > 400, f'workflow-inline stretched full-bleed instead of centering: {wide_wf}'
            wide_page.screenshot(path=str(output_dir / '07b-widescreen-post-intake-proactive-guidance.png'))
            record(
                'widescreen_1920_new_archive_intake_alignment_and_proactive_guidance',
                {
                    'companion_x': round(wide_comp['x'], 1),
                    'companion_width': round(wide_comp['width'], 1),
                    'workflow_x': round(wide_wf['x'], 1),
                    'workflow_width': round(wide_wf['width'], 1),
                },
            )
            ctx_wide.close()
        finally:
            browser.close()

        # Optional: run WebKit (iOS WKWebView) check when matching Playwright WebKit revision is installed
        if Path(pw.webkit.executable_path).is_file():
            webkit_browser = pw.webkit.launch(headless=True)
            try:
                wk_ctx = webkit_browser.new_context(
                    viewport={'width': 390, 'height': 844},
                    is_mobile=True,
                    has_touch=True,
                )
                wk_page = wk_ctx.new_page()
                wk_page.on('pageerror', lambda err: summary['page_errors'].append(f'webkit:{err}'))
                login_with_phone(wk_page, base_url, accounts['nurse']['mobile'], sms_code)
                wk_page.get_by_role('button', name='打开客户目录').click()
                wk_page.locator('.resident-row').filter(has_text='虚构迁入客户·张先生').click()
                chat_composer(wk_page).wait_for(state='visible', timeout=30000)
                assert_no_horizontal_overflow(wk_page, 'webkit-390x844')
                wk_page.set_viewport_size({'width': 390, 'height': 440})
                wk_page.wait_for_timeout(350)
                wk_composer = chat_composer(wk_page).bounding_box()
                assert wk_composer and (wk_composer['y'] + wk_composer['height']) <= 440
                record('webkit_ios_wkwebview_390x844_and_390x440')
                wk_ctx.close()
            finally:
                webkit_browser.close()

    assert not summary['page_errors'], f"Uncaught page errors: {summary['page_errors']}"
    report_path = output_dir / 'e2e-summary.json'
    report_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    return summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--base-url', default='http://127.0.0.1:5174')
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--output', type=Path, default=Path('.private/cloud-browser-mobile-e2e/artifacts'))
    args = parser.parse_args()

    manifest = json.loads(args.manifest.read_text(encoding='utf-8'))
    assert manifest.get('synthetic_only') is True, 'Refusing non-synthetic E2E manifest'
    summary = run_suite(args.base_url.rstrip('/'), manifest, args.output)
    print(json.dumps({'passed_checks': len(summary['checks']), 'page_errors': 0}, ensure_ascii=False))


if __name__ == '__main__':
    main()
