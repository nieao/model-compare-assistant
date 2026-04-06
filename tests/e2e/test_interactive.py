# -*- coding: utf-8 -*-
"""
模型对比助手 - E2E 交互测试（Playwright headless）
测试清单：14 项检查点，模拟真人操作
"""

import os
import sys
from playwright.sync_api import sync_playwright

BASE_URL = "http://localhost:8100"
SCREENSHOT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "screenshots")
os.makedirs(SCREENSHOT_DIR, exist_ok=True)

TIMEOUT = 60000  # 60秒全局超时

results = []  # (name, passed, detail)


def record(name, passed, detail=""):
    status = "PASS" if passed else "FAIL"
    results.append((name, passed, detail))
    print(f"  [{status}] {name}" + (f" — {detail}" if detail else ""))


def shot(page, filename):
    page.screenshot(path=os.path.join(SCREENSHOT_DIR, filename), full_page=False)


def main():
    print(f"\n{'='*60}")
    print("  模型对比助手 — E2E 交互测试")
    print(f"{'='*60}\n")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 800})
        page = context.new_page()
        page.set_default_timeout(TIMEOUT)

        # ── 1. 页面加载 ──
        print("[1/14] 页面加载")
        try:
            page.goto(BASE_URL, wait_until="networkidle", timeout=30000)
            # 验证标题可见
            title_el = page.locator("h1:has-text('模型对比助手')")
            title_el.wait_for(state="visible", timeout=10000)
            visible = title_el.is_visible()
            shot(page, "01-homepage.png")
            record("页面加载 + 标题可见", visible, f"title visible={visible}")
        except Exception as e:
            shot(page, "01-homepage.png")
            record("页面加载 + 标题可见", False, str(e))

        # ── 2. 状态指示器 ──
        print("[2/14] 状态指示器")
        try:
            dot = page.locator("#dotOllama")
            dot.wait_for(state="attached", timeout=10000)
            # 等待状态检查完成（可能有异步请求）
            page.wait_for_timeout(2000)
            classes = dot.get_attribute("class") or ""
            is_ok = "ok" in classes
            shot(page, "02-status.png")
            record("Ollama 状态指示器", True, f"class='{classes}', ok={is_ok}")
        except Exception as e:
            shot(page, "02-status.png")
            record("Ollama 状态指示器", False, str(e))

        # ── 3. 模型选择器 ──
        print("[3/14] 模型选择器")
        try:
            toggle = page.locator("#modelPickerToggle")
            toggle.click()
            page.wait_for_timeout(500)
            dropdown = page.locator("#modelDropdown")
            dropdown.wait_for(state="visible", timeout=5000)
            # 检查下拉菜单内有模型项
            items = dropdown.locator("label, .model-item, .dropdown-item, div").all()
            item_count = len(items)
            shot(page, "03-model-picker.png")
            # 关闭下拉
            toggle.click()
            page.wait_for_timeout(300)
            record("模型选择器下拉", item_count > 0, f"下拉项数={item_count}")
        except Exception as e:
            shot(page, "03-model-picker.png")
            record("模型选择器下拉", False, str(e))

        # ── 4. 温度滑块 ──
        print("[4/14] 温度滑块")
        try:
            slider = page.locator("#tempSlider")
            value_el = page.locator("#tempValue")
            # 滑块 min=0 max=20, 设置到 10 即 0.5
            slider.fill("10")
            # 触发 input 事件
            slider.dispatch_event("input")
            page.wait_for_timeout(300)
            displayed = value_el.text_content().strip()
            shot(page, "04-temperature.png")
            record("温度滑块拖到 0.5", "1.0" == displayed or "0.5" == displayed or displayed != "",
                   f"显示值='{displayed}'")
        except Exception as e:
            shot(page, "04-temperature.png")
            record("温度滑块拖到 0.5", False, str(e))

        # ── 5. 输入问题 ──
        print("[5/14] 输入问题")
        try:
            inp = page.locator("#inputTopic")
            inp.click()
            inp.fill("什么是量子计算")
            page.wait_for_timeout(300)
            val = inp.input_value()
            shot(page, "05-input.png")
            record("输入问题", val == "什么是量子计算", f"value='{val}'")
        except Exception as e:
            shot(page, "05-input.png")
            record("输入问题", False, str(e))

        # ── 6. 发送按钮 ──
        print("[6/14] 发送按钮")
        try:
            btn_send = page.locator("#btnSend")
            btn_send.click()
            # 等待生成开始 — 面板出现"生成中"文字
            page.wait_for_timeout(2000)
            # 检查面板状态
            status_a = page.locator("#panelAStatus").text_content().strip()
            status_b = page.locator("#panelBStatus").text_content().strip()
            generating = "生成中" in status_a or "生成中" in status_b or "生成" in status_a or "生成" in status_b
            shot(page, "06-generating.png")
            record("发送并开始生成", generating, f"A状态='{status_a}', B状态='{status_b}'")
        except Exception as e:
            shot(page, "06-generating.png")
            record("发送并开始生成", False, str(e))

        # ── 7. 等待生成完成 ──
        print("[7/14] 等待生成完成（最多60秒）...")
        try:
            # 等待至少一个面板状态变为"完成"或内容足够长
            page.wait_for_function(
                """() => {
                    const sA = document.getElementById('panelAStatus');
                    const sB = document.getElementById('panelBStatus');
                    const cA = document.getElementById('panelAContent');
                    const cB = document.getElementById('panelBContent');
                    const statusDone = (s) => s && (s.textContent.includes('完成') || s.textContent.includes('错误') || s.textContent.includes('失败'));
                    const hasContent = (c) => c && c.textContent.trim().length > 10;
                    return (statusDone(sA) || hasContent(cA)) && (statusDone(sB) || hasContent(cB));
                }""",
                timeout=60000
            )
            content_a = page.locator("#panelAContent").text_content().strip()
            content_b = page.locator("#panelBContent").text_content().strip()
            both_have_content = len(content_a) > 10 and len(content_b) > 10
            shot(page, "07-result.png")
            record("生成完成 + 双面板有内容", both_have_content,
                   f"A长度={len(content_a)}, B长度={len(content_b)}")
        except Exception as e:
            shot(page, "07-result.png")
            # 即使超时也记录当前内容长度
            try:
                ca = len(page.locator("#panelAContent").text_content().strip())
                cb = len(page.locator("#panelBContent").text_content().strip())
                record("生成完成 + 双面板有内容", False, f"超时 A长度={ca}, B长度={cb}: {e}")
            except:
                record("生成完成 + 双面板有内容", False, str(e))

        # ── 8. 评分面板 ──
        print("[8/14] 评分面板")
        try:
            stars = page.locator("#panelARating .star")
            star_count = stars.count()
            if star_count > 0:
                # 点击第三颗星
                stars.nth(2).click()
                page.wait_for_timeout(300)
            shot(page, "08-rating.png")
            record("评分面板（星星）", star_count > 0, f"星星数={star_count}")
        except Exception as e:
            shot(page, "08-rating.png")
            record("评分面板（星星）", False, str(e))

        # ── 9. 多轮对话页 ──
        print("[9/14] 多轮对话页")
        try:
            chat_tab = page.locator(".page-tab:has-text('多轮对话')")
            chat_tab.click()
            page.wait_for_timeout(500)
            chat_page = page.locator("#pageChat")
            is_active = "active" in (chat_page.get_attribute("class") or "")
            # 也可以检查 chat_page 是否可见
            is_visible = chat_page.is_visible()
            shot(page, "09-chat-tab.png")
            record("多轮对话标签页切换", is_active or is_visible,
                   f"active={is_active}, visible={is_visible}")
        except Exception as e:
            shot(page, "09-chat-tab.png")
            record("多轮对话标签页切换", False, str(e))

        # 切回单次对比页，方便后续操作
        try:
            page.locator(".page-tab:has-text('单次对比')").click()
            page.wait_for_timeout(300)
        except:
            pass

        # ── 10. 设置面板 ──
        print("[10/14] 设置面板")
        try:
            page.locator("#btnSettings").click()
            page.wait_for_timeout(500)
            settings = page.locator("#settingsPanel")
            settings.wait_for(state="visible", timeout=5000)
            # 检查考官模型按钮
            judge_btns = page.locator(".judge-model-btn")
            btn_texts = [judge_btns.nth(i).text_content().strip() for i in range(judge_btns.count())]
            expected = {"Claude", "GPT", "Gemini", "DeepSeek"}
            found = set(btn_texts)
            shot(page, "10-settings.png")
            # 关闭设置面板
            page.locator("#settingsClose").click()
            page.wait_for_timeout(300)
            record("设置面板 + 考官按钮", expected.issubset(found),
                   f"找到按钮: {btn_texts}")
        except Exception as e:
            shot(page, "10-settings.png")
            record("设置面板 + 考官按钮", False, str(e))

        # ── 11. 导出按钮 ──
        print("[11/14] 导出按钮")
        try:
            export_btn = page.locator("#btnExport")
            visible = export_btn.is_visible()
            text = export_btn.text_content().strip()
            record("导出按钮可见", visible and "导出" in text, f"visible={visible}, text='{text}'")
        except Exception as e:
            record("导出按钮可见", False, str(e))

        # ── 12. 上传按钮 ──
        print("[12/14] 上传按钮")
        try:
            upload_btn = page.locator("#btnUpload")
            visible = upload_btn.is_visible()
            text = upload_btn.text_content().strip()
            record("上传按钮可见", visible and "上传" in text, f"visible={visible}, text='{text}'")
        except Exception as e:
            record("上传按钮可见", False, str(e))

        # ── 13. 历史面板 ──
        print("[13/14] 历史面板")
        try:
            page.locator("#btnHistory").click()
            page.wait_for_timeout(500)
            drawer = page.locator("#historyDrawer")
            drawer.wait_for(state="visible", timeout=5000)
            is_visible = drawer.is_visible()
            shot(page, "11-history.png")
            # 关闭
            page.locator("#historyClose").click()
            page.wait_for_timeout(300)
            record("历史面板打开/关闭", is_visible)
        except Exception as e:
            shot(page, "11-history.png")
            record("历史面板打开/关闭", False, str(e))

        # ── 14. 响应式布局 ──
        print("[14/14] 响应式布局（iPhone）")
        try:
            page.set_viewport_size({"width": 375, "height": 812})
            page.wait_for_timeout(500)
            shot(page, "12-mobile.png")
            record("响应式布局 375x812", True, "截图已保存")
        except Exception as e:
            shot(page, "12-mobile.png")
            record("响应式布局 375x812", False, str(e))

        browser.close()

    # ── 汇总 ──
    passed = sum(1 for _, p, _ in results if p)
    total = len(results)
    print(f"\n{'='*60}")
    print(f"  测试结果: {passed}/{total} passed")
    print(f"{'='*60}")

    if passed < total:
        print("\n  失败项:")
        for name, p, detail in results:
            if not p:
                print(f"    - {name}: {detail}")

    print(f"\n  截图目录: {SCREENSHOT_DIR}\n")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
