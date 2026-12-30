import asyncio
from datetime import datetime
import json
import os
import re
from playwright.async_api import async_playwright, expect


class DynamicAutomationEngine:

    def __init__(self, browser):
        self.browser = browser
        self.variables = {}
        self.db_conn = None
        self.db_type = None
        os.makedirs("screenshots", exist_ok=True)
        os.makedirs("downloads", exist_ok=True)

    def resolve_variables(self, value):
        if not isinstance(value, str):
            return value
        for k, v in self.variables.items():
            value = value.replace(f"{{{{{k}}}}}", str(v))
        return value

    async def get_target_context(self, page, step):
        iframe_selector = step.get("iframe")
        if iframe_selector:
            return page.frame_locator(iframe_selector)
        return page

    async def locate_element(self, page, step, wait_for_visible=True):
        ctx = await self.get_target_context(page, step)
        target_method = step.get("target_method", "screen_value").lower()
        target = self.resolve_variables(step.get("target", ""))
        action = step.get("action", "")
        timeout_ms = step.get("timeout_sec", 10) * 1000
        index = step.get("index", 0)

        if target_method == "xpath":
            locator = ctx.locator(f"xpath={target}").nth(index)
        elif target_method == "css":
            locator = ctx.locator(target).nth(index)
        elif target_method == "id":
            locator = ctx.locator(f"#{target}").nth(index)
        elif target_method == "placeholder":
            locator = ctx.get_by_placeholder(target, exact=False).nth(index)
        elif target_method == "label":
            locator = ctx.get_by_label(target, exact=False).nth(index)
        elif target_method == "role":
            parts = target.split(":", 1)
            role_name = parts[0].strip()
            acc_name = parts[1].strip() if len(parts) > 1 else None
            locator = ctx.get_by_role(role_name, name=acc_name, exact=False).nth(index)
        elif target_method == "testid":
            locator = ctx.get_by_test_id(target).nth(index)
        elif target_method == "alt_text":
            locator = ctx.get_by_alt_text(target, exact=False).nth(index)
        elif target_method == "title":
            locator = ctx.get_by_title(target, exact=False).nth(index)
        elif target_method == "screen_value":
            if action in [
                "type",
                "clear_and_type",
                "type_sequentially",
                "select_dropdown",
                "upload_file",
                "select_date",
                "select_lookup",
            ]:
                locator = (
                    ctx.get_by_label(target, exact=False)
                    .or_(ctx.get_by_placeholder(target, exact=False))
                    .nth(index)
                )
            else:
                locator = ctx.get_by_text(target, exact=False).nth(index)
        else:
            locator = ctx.get_by_text(target, exact=False).nth(index)

        if wait_for_visible:
            await locator.wait_for(state="visible", timeout=timeout_ms)
        return locator

    async def take_screenshot(self, page, tc_id, step_num, status_tag):
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        ss_path = f"screenshots/{tc_id}_step{step_num}_{status_tag}_{timestamp}.png"
        await page.screenshot(path=ss_path, full_page=False)
        return ss_path

    def connect_database(self, step):
        db_type = step.get("db_type", "mssql").lower()
        self.db_type = db_type

        if self.db_conn:
            try:
                self.db_conn.close()
            except Exception:
                pass

        if db_type in ["mssql", "sqlserver"]:
            import pyodbc
            conn_str = step.get("connection_string")
            if not conn_str:
                driver = step.get("driver", "{ODBC Driver 17 for SQL Server}")
                server = self.resolve_variables(step.get("server", ""))
                database = self.resolve_variables(step.get("database", ""))
                username = self.resolve_variables(step.get("username", ""))
                password = self.resolve_variables(step.get("password", ""))
                if username:
                    conn_str = (
                        f"DRIVER={driver};SERVER={server};DATABASE={database};"
                        f"UID={username};PWD={password};TrustServerCertificate=yes;"
                    )
                else:
                    conn_str = (
                        f"DRIVER={driver};SERVER={server};DATABASE={database};"
                        f"Trusted_Connection=yes;TrustServerCertificate=yes;"
                    )
            self.db_conn = pyodbc.connect(conn_str, autocommit=True)

        elif db_type == "mysql":
            import mysql.connector
            self.db_conn = mysql.connector.connect(
                host=self.resolve_variables(step.get("server", "localhost")),
                port=int(step.get("port", 3306)),
                database=self.resolve_variables(step.get("database", "")),
                user=self.resolve_variables(step.get("username", "")),
                password=self.resolve_variables(step.get("password", "")),
                autocommit=True,
            )

        elif db_type in ["postgres", "postgresql"]:
            import psycopg2
            self.db_conn = psycopg2.connect(
                host=self.resolve_variables(step.get("server", "localhost")),
                port=int(step.get("port", 5432)),
                dbname=self.resolve_variables(step.get("database", "")),
                user=self.resolve_variables(step.get("username", "")),
                password=self.resolve_variables(step.get("password", "")),
            )
            self.db_conn.autocommit = True

        elif db_type == "sqlite":
            import sqlite3
            db_path = self.resolve_variables(step.get("database", "test.db"))
            self.db_conn = sqlite3.connect(db_path, isolation_level=None)

        else:
            raise ValueError(f"Unsupported db_type: '{db_type}'")

    def execute_db_non_query(self, step):
        if not self.db_conn:
            raise RuntimeError("Database not connected. Run 'db_connect' step first.")
        query = self.resolve_variables(step.get("query", step.get("data_value", "")))
        cursor = self.db_conn.cursor()
        cursor.execute(query)
        affected = cursor.rowcount
        try:
            self.db_conn.commit()
        except Exception:
            pass
        cursor.close()
        save_count_var = step.get("save_rowcount_to")
        if save_count_var:
            self.variables[save_count_var] = affected
        return affected

    def execute_db_select(self, step):
        if not self.db_conn:
            raise RuntimeError("Database not connected. Run 'db_connect' step first.")
        query = self.resolve_variables(step.get("query", step.get("data_value", "")))
        cursor = self.db_conn.cursor()
        cursor.execute(query)
        row = cursor.fetchone()
        columns = [desc[0] for desc in cursor.description] if cursor.description else []
        cursor.close()

        if not row:
            if step.get("allow_empty", False):
                return {}
            raise ValueError(f"SELECT query returned no rows: {query}")

        row_dict = dict(zip(columns, row))
        save_to = step.get("save_to", {})

        if isinstance(save_to, dict) and save_to:
            for col_name, var_name in save_to.items():
                matched_key = next(
                    (k for k in row_dict if k.lower() == col_name.lower()), None
                )
                if matched_key is None:
                    raise KeyError(f"Column '{col_name}' not found in result: {list(row_dict.keys())}")
                val = row_dict[matched_key]
                self.variables[var_name] = "" if val is None else str(val).strip()
        elif isinstance(save_to, str) and save_to:
            val = row[0]
            self.variables[save_to] = "" if val is None else str(val).strip()
        else:
            for k, v in row_dict.items():
                self.variables[k] = "" if v is None else str(v).strip()

        return row_dict

    async def handle_date_picker(self, page, step, data_val, timeout_ms):
        date_mode = step.get("date_mode", "auto").lower()
        el = await self.locate_element(page, step, wait_for_visible=True)

        if date_mode in ["auto", "fill"]:
            await el.evaluate("node => node.removeAttribute('readonly')")
            await el.fill(str(data_val))
            await el.press("Tab")

        elif date_mode == "js":
            await el.evaluate(
                """(node, val) => {
                    node.removeAttribute('readonly');
                    node.value = val;
                    node.dispatchEvent(new Event('input', { bubbles: true }));
                    node.dispatchEvent(new Event('change', { bubbles: true }));
                }""",
                str(data_val),
            )

        elif date_mode == "calendar":
            await el.click(timeout=timeout_ms)
            nav_target = self.resolve_variables(step.get("nav_target", ""))
            nav_clicks = int(step.get("nav_clicks", 0))
            if nav_target and nav_clicks > 0:
                nav_step = {
                    "target": nav_target,
                    "target_method": step.get("nav_target_method", "css"),
                    "timeout_sec": step.get("timeout_sec", 10),
                }
                for _ in range(nav_clicks):
                    nav_el = await self.locate_element(page, nav_step, wait_for_visible=True)
                    await nav_el.click(timeout=timeout_ms)
                    await asyncio.sleep(0.2)

            day_target = self.resolve_variables(step.get("day_target", str(data_val)))
            day_step = {
                "target": day_target,
                "target_method": step.get("day_target_method", "screen_value"),
                "timeout_sec": step.get("timeout_sec", 10),
                "index": step.get("day_index", 0),
            }
            day_el = await self.locate_element(page, day_step, wait_for_visible=True)
            await day_el.click(timeout=timeout_ms)
        else:
            raise ValueError(f"Unknown date_mode: '{date_mode}'")

    async def handle_lookup(self, page, step, data_val, timeout_ms):
        ctx = await self.get_target_context(page, step)
        trigger_target = self.resolve_variables(step.get("trigger_target", ""))

        if trigger_target:
            trig_step = {
                "target": trigger_target,
                "target_method": step.get("trigger_target_method", "css"),
                "timeout_sec": step.get("timeout_sec", 10),
                "iframe": step.get("iframe"),
            }
            trig_el = await self.locate_element(page, trig_step, wait_for_visible=True)
            await trig_el.click(timeout=timeout_ms)

        if step.get("target"):
            input_el = await self.locate_element(page, step, wait_for_visible=True)
            await input_el.click(timeout=timeout_ms)
            if data_val != "":
                await input_el.fill("")
                await input_el.press_sequentially(str(data_val), delay=80)

        lookup_wait = step.get("lookup_wait_sec", 1.0)
        if lookup_wait > 0:
            await asyncio.sleep(lookup_wait)

        select_value = self.resolve_variables(step.get("select_value", str(data_val)))
        option_target = self.resolve_variables(step.get("option_target", ""))
        option_method = step.get("option_target_method", "screen_value").lower()
        option_index = step.get("option_index", 0)

        if option_target:
            opt_step = {
                "target": option_target,
                "target_method": option_method,
                "timeout_sec": step.get("timeout_sec", 10),
                "index": option_index,
                "iframe": step.get("iframe"),
            }
            opt_el = await self.locate_element(page, opt_step, wait_for_visible=True)
            await opt_el.click(timeout=timeout_ms)
        else:
            opt_el = ctx.get_by_text(str(select_value), exact=False).nth(option_index)
            await opt_el.wait_for(state="visible", timeout=timeout_ms)
            await opt_el.click(timeout=timeout_ms)

    async def execute_test_case(self, test_json):
        tc_id = test_json.get("test_case_id", "TC-01")
        tc_name = test_json.get("test_case_name", "Dynamic Test")
        url = test_json.get("url")
        steps = test_json.get("steps", [])
        global_ss = test_json.get("screenshot", False)
        viewport = test_json.get("viewport", {"width": 1280, "height": 720})

        print("\n==========================================")
        print(f"STARTING: [{tc_id}] {tc_name}")
        print(f"URL: {url}")
        print("==========================================")

        context = await self.browser.new_context(viewport=viewport, accept_downloads=True)
        page = await context.new_page()

        dialog_action = test_json.get("dialog_handler", "accept")
        page.on(
            "dialog",
            lambda dialog: asyncio.create_task(
                dialog.accept() if dialog_action == "accept" else dialog.dismiss()
            ),
        )

        report = {
            "test_case_id": tc_id,
            "test_case_name": tc_name,
            "status": "PASSED",
            "extracted_variables": self.variables,
            "steps_log": [],
        }

        try:
            if url:
                await page.goto(url, wait_until="domcontentloaded", timeout=30000)

            step_index = 0
            while step_index < len(steps):
                st = steps[step_index]
                step_num = st.get("step", step_index + 1)
                action = st.get("action", "").lower()
                target = self.resolve_variables(st.get("target", ""))
                data_val = self.resolve_variables(st.get("data_value", ""))
                wait_sec = st.get("time_sec", st.get("delay_sec", 0.5))
                timeout_ms = st.get("timeout_sec", 10) * 1000
                need_ss = st.get("screenshot", global_ss)
                optional = st.get("optional", False)

                print(f"  > Step {step_num}: Action=[{action.upper()}] | Target='{target}'")

                try:
                    # 1. Database Actions
                    if action == "db_connect":
                        self.connect_database(st)
                    elif action in ["db_execute", "db_update"]:
                        affected = self.execute_db_non_query(st)
                        print(f"     Rows affected: {affected}")
                    elif action == "db_select":
                        row_data = self.execute_db_select(st)
                        print(f"     Fetched row: {row_data}")
                    elif action == "db_close":
                        if self.db_conn:
                            self.db_conn.close()
                            self.db_conn = None

                    # 2. Date Picker & Lookup Actions
                    elif action in ["select_date", "date_picker"]:
                        await self.handle_date_picker(page, st, data_val, timeout_ms)
                    elif action in ["select_lookup", "lookup"]:
                        await self.handle_lookup(page, st, data_val, timeout_ms)

                    # 3. Navigation Actions
                    elif action == "navigate":
                        await page.goto(str(data_val or target), wait_until="domcontentloaded", timeout=30000)
                    elif action == "reload":
                        await page.reload(wait_until="domcontentloaded")
                    elif action == "go_back":
                        await page.go_back()
                    elif action == "go_forward":
                        await page.go_forward()

                    # 4. Mouse & Click Actions
                    elif action == "click":
                        el = await self.locate_element(page, st)
                        await el.click(timeout=timeout_ms)
                    elif action == "force_click":
                        el = await self.locate_element(page, st, wait_for_visible=False)
                        await el.click(force=True, timeout=timeout_ms)
                    elif action == "double_click":
                        el = await self.locate_element(page, st)
                        await el.dblclick(timeout=timeout_ms)
                    elif action == "right_click":
                        el = await self.locate_element(page, st)
                        await el.click(button="right", timeout=timeout_ms)
                    elif action == "hover":
                        el = await self.locate_element(page, st)
                        await el.hover(timeout=timeout_ms)
                    elif action == "drag_and_drop":
                        source_el = await self.locate_element(page, st)
                        dest_step = {
                            "target": data_val,
                            "target_method": st.get("dest_target_method", st.get("target_method", "css")),
                        }
                        dest_el = await self.locate_element(page, dest_step)
                        await source_el.drag_to(dest_el)

                    # 5. Input & Form Actions
                    elif action in ["type", "clear_and_type"]:
                        el = await self.locate_element(page, st)
                        await el.fill(str(data_val))
                    elif action == "type_sequentially":
                        el = await self.locate_element(page, st)
                        await el.press_sequentially(str(data_val), delay=100)
                    elif action == "clear":
                        el = await self.locate_element(page, st)
                        await el.clear()
                    elif action == "check":
                        el = await self.locate_element(page, st)
                        await el.check()
                    elif action == "uncheck":
                        el = await self.locate_element(page, st)
                        await el.uncheck()
                    elif action == "select_dropdown":
                        el = await self.locate_element(page, st)
                        select_by = st.get("select_by", "label")
                        if select_by == "value":
                            await el.select_option(value=str(data_val))
                        elif select_by == "index":
                            await el.select_option(index=int(data_val))
                        else:
                            await el.select_option(label=str(data_val))
                    elif action == "upload_file":
                        el = await self.locate_element(page, st, wait_for_visible=False)
                        await el.set_input_files(data_val)

                    # 6. Keyboard Actions
                    elif action == "press_enter":
                        await page.keyboard.press("Enter")
                    elif action == "press_key":
                        await page.keyboard.press(str(data_val))

                    # 7. Scrolling Actions
                    elif action == "scroll_to_element":
                        el = await self.locate_element(page, st, wait_for_visible=False)
                        await el.scroll_into_view_if_needed()
                    elif action == "scroll_page":
                        direction = str(data_val).lower()
                        if direction == "bottom":
                            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                        elif direction == "top":
                            await page.evaluate("window.scrollTo(0, 0)")
                        else:
                            pixels = int(data_val) if str(data_val).lstrip("-").isdigit() else 500
                            await page.evaluate(f"window.scrollBy(0, {pixels})")

                    # 8. Wait & Sync Actions
                    elif action == "wait":
                        w_time = st.get("timeout_sec", wait_sec)
                        await asyncio.sleep(w_time)
                    elif action == "wait_for_visible":
                        await self.locate_element(page, st, wait_for_visible=True)
                    elif action == "wait_for_hidden":
                        el = await self.locate_element(page, st, wait_for_visible=False)
                        await el.wait_for(state="hidden", timeout=timeout_ms)
                    elif action == "wait_for_network":
                        await page.wait_for_load_state("networkidle", timeout=timeout_ms)

                    # 9. Assertions / Verifications
                    elif action == "verify_visible":
                        el = await self.locate_element(page, st)
                        await expect(el).to_be_visible(timeout=timeout_ms)
                    elif action == "verify_hidden":
                        el = await self.locate_element(page, st, wait_for_visible=False)
                        await expect(el).to_be_hidden(timeout=timeout_ms)
                    elif action == "verify_text":
                        el = await self.locate_element(page, st)
                        if st.get("exact", False):
                            await expect(el).to_have_text(str(data_val), timeout=timeout_ms)
                        else:
                            await expect(el).to_contain_text(str(data_val), timeout=timeout_ms)
                    elif action == "verify_value":
                        el = await self.locate_element(page, st)
                        await expect(el).to_have_value(str(data_val), timeout=timeout_ms)
                    elif action == "verify_url":
                        await expect(page).to_have_url(re.compile(str(data_val)), timeout=timeout_ms)
                    elif action == "verify_title":
                        await expect(page).to_have_title(re.compile(str(data_val)), timeout=timeout_ms)
                    elif action == "verify_enabled":
                        el = await self.locate_element(page, st)
                        await expect(el).to_be_enabled(timeout=timeout_ms)
                    elif action == "verify_disabled":
                        el = await self.locate_element(page, st)
                        await expect(el).to_be_disabled(timeout=timeout_ms)

                    # 10. Data Extraction, Tabs & Browser Utilities
                    elif action == "set_variable":
                        var_name = str(st.get("var_name", target))
                        self.variables[var_name] = data_val
                    elif action == "store_text":
                        el = await self.locate_element(page, st)
                        extracted = (await el.inner_text()).strip()
                        var_name = str(data_val or "saved_var")
                        self.variables[var_name] = extracted
                    elif action == "store_attribute":
                        el = await self.locate_element(page, st)
                        attr_name = st.get("attribute", "href")
                        extracted = await el.get_attribute(attr_name)
                        var_name = str(data_val or "saved_attr")
                        self.variables[var_name] = extracted
                    elif action == "switch_tab":
                        tab_index = int(data_val) if str(data_val).lstrip("-").isdigit() else -1
                        page = context.pages[tab_index]
                        await page.bring_to_front()
                    elif action == "close_tab":
                        await page.close()
                        if context.pages:
                            page = context.pages[-1]
                            await page.bring_to_front()
                    elif action == "execute_js":
                        await page.evaluate(str(data_val))
                    elif action == "screenshot":
                        await self.take_screenshot(page, tc_id, step_num, "MANUAL")

                    # 11. Conditional Decision
                    elif action == "decision":
                        decision_cfg = st.get("decision", {})
                        cond = decision_cfg.get("condition", "if_visible")
                        on_true = decision_cfg.get("on_true", "NEXT")
                        on_false = decision_cfg.get("on_false", "FAIL")
                        is_found = False
                        try:
                            await self.locate_element(page, st, wait_for_visible=True)
                            is_found = True
                        except Exception:
                            is_found = False
                        condition_met = is_found if cond == "if_visible" else (not is_found)
                        outcome = on_true if condition_met else on_false
                        if outcome in ["PASS", "FAIL"]:
                            report["status"] = "PASSED" if outcome == "PASS" else "FAILED"
                            log_entry = {
                                "step": step_num,
                                "action": action,
                                "result": "OK" if outcome == "PASS" else "FAILED",
                            }
                            if need_ss:
                                log_entry["screenshot"] = await self.take_screenshot(page, tc_id, step_num, outcome)
                            report["steps_log"].append(log_entry)
                            break
                        elif outcome == "SKIP_NEXT":
                            step_index += 1
                    else:
                        raise ValueError(f"Unknown action: '{action}'")

                    print(f"     OK: {action}")
                    if action != "wait" and not action.startswith("db_") and wait_sec > 0:
                        await asyncio.sleep(wait_sec)

                    log_entry = {"step": step_num, "action": action, "result": "OK"}
                    if need_ss and action not in ["screenshot", "db_connect", "db_execute", "db_select"]:
                        log_entry["screenshot"] = await self.take_screenshot(page, tc_id, step_num, "PASS")
                    report["steps_log"].append(log_entry)

                except Exception as step_err:
                    err_msg = str(step_err).splitlines()[0] if str(step_err) else "Unknown error"
                    if optional:
                        print(f"     SKIPPED (Optional): {err_msg}")
                        report["steps_log"].append({
                            "step": step_num,
                            "action": action,
                            "result": "SKIPPED",
                            "error": err_msg,
                        })
                    else:
                        print(f"     FAILED: {err_msg}")
                        log_entry = {
                            "step": step_num,
                            "action": action,
                            "result": "FAILED",
                            "error": err_msg,
                        }
                        if need_ss and not action.startswith("db_"):
                            log_entry["screenshot"] = await self.take_screenshot(page, tc_id, step_num, "FAIL")
                        report["status"] = "FAILED"
                        report["steps_log"].append(log_entry)
                        break

                step_index += 1

        except Exception as e:
            print(f"Critical Error: {e}")
            report["status"] = "FAILED"
            report["error"] = str(e)

        finally:
            if self.db_conn:
                try:
                    self.db_conn.close()
                    self.db_conn = None
                except Exception:
                    pass
            await asyncio.sleep(1)
            await context.close()
            print(f"\nRESULT [{tc_id}]: {report['status']}")

        return report


async def main():
    with open("test_payload.json", "r", encoding="utf-8") as f:
        payload = json.load(f)

    test_cases = payload if isinstance(payload, list) else [payload]
    all_reports = []

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=False,
            args=["--disable-dev-shm-usage", "--no-sandbox"],
        )
        engine = DynamicAutomationEngine(browser)

        for tc in test_cases:
            result = await engine.execute_test_case(tc)
            all_reports.append(result)

        output_data = all_reports if isinstance(payload, list) else all_reports[0]
        with open("test_report.json", "w", encoding="utf-8") as rf:
            json.dump(output_data, rf, indent=4, ensure_ascii=False)
        print("\nAll reports saved successfully to test_report.json")

        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
