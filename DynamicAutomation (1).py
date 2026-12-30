import asyncio
import base64
import csv
from datetime import datetime, timedelta
import email
import imaplib
import importlib.util
import json
import os
import random
import re
import shutil
import sqlite3
import string
import sys
import time
import uuid

from playwright.async_api import async_playwright, expect

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


class DynamicAutomationEngine:

    def __init__(self, playwright_instance, browser, global_config=None):
        self.p = playwright_instance
        self.browser = browser
        self.global_config = global_config or {}
        self.variables = {}
        self.db_conn = None
        self.db_type = None

        for folder in ["screenshots", "downloads", "videos", "traces", "reports", "auth_states", "baselines"]:
            os.makedirs(folder, exist_ok=True)

        self.cleanup_old_files(days=self.global_config.get("cleanup_days", 7))

    def cleanup_old_files(self, days=7):
        if not days or days <= 0:
            return
        cutoff = time.time() - (days * 86400)
        for folder in ["screenshots", "videos", "traces", "reports"]:
            if not os.path.exists(folder):
                continue
            for fname in os.listdir(folder):
                fpath = os.path.join(folder, fname)
                if os.path.isfile(fpath) and os.path.getmtime(fpath) < cutoff:
                    try:
                        os.remove(fpath)
                    except Exception:
                        pass

    def resolve_variables(self, value):
        if isinstance(value, dict):
            return {k: self.resolve_variables(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.resolve_variables(v) for v in value]
        if not isinstance(value, str):
            return value

        # Environment variables: {{ENV:VAR_NAME}}
        def env_replacer(match):
            env_key = match.group(1)
            return os.environ.get(env_key, "")

        value = re.sub(r"\{\{ENV:([^}]+)\}\}", env_replacer, value)

        # Dynamic built-in generators
        now = datetime.now()
        rand_digits = "".join(random.choices(string.digits, k=6))
        rand_str = "".join(random.choices(string.ascii_lowercase, k=6))

        dynamic_map = {
            "RANDOM_EMAIL": f"user_{rand_str}_{random.randint(10,99)}@example.com",
            "RANDOM_PHONE": f"98{random.randint(10000000, 99999999)}",
            "RANDOM_NUMBER": rand_digits,
            "RANDOM_STRING": rand_str,
            "UUID": str(uuid.uuid4()),
            "TODAY": now.strftime("%Y-%m-%d"),
            "TODAY_DMY": now.strftime("%d-%m-%Y"),
            "TODAY_MDY": now.strftime("%m/%d/%Y"),
            "NOW": now.strftime("%Y-%m-%d %H:%M:%S"),
            "TIMESTAMP": str(int(now.timestamp())),
        }
        for dk, dv in dynamic_map.items():
            value = value.replace(f"{{{{{dk}}}}}", dv)

        # Date offset support: {{TODAY+7}} or {{TODAY-3}}
        def date_offset_replacer(match):
            sign = match.group(1)
            days_offset = int(match.group(2))
            delta = timedelta(days=days_offset if sign == "+" else -days_offset)
            return (now + delta).strftime("%Y-%m-%d")

        value = re.sub(r"\{\{TODAY([+-])(\d+)\}\}", date_offset_replacer, value)

        # Stored runtime variables
        for k, v in self.variables.items():
            value = value.replace(f"{{{{{k}}}}}", str(v))

        return value

    async def get_target_context(self, page, step):
        iframe_selector = step.get("iframe")
        if iframe_selector:
            return page.frame_locator(iframe_selector)
        return page

    def _build_locator(self, ctx, target_method, target, action, index):
        if target_method == "xpath":
            return ctx.locator(f"xpath={target}").nth(index)
        elif target_method == "css":
            return ctx.locator(target).nth(index)
        elif target_method == "id":
            return ctx.locator(f"#{target}").nth(index)
        elif target_method == "placeholder":
            return ctx.get_by_placeholder(target, exact=False).nth(index)
        elif target_method == "label":
            return ctx.get_by_label(target, exact=False).nth(index)
        elif target_method == "role":
            parts = target.split(":", 1)
            role_name = parts[0].strip()
            acc_name = parts[1].strip() if len(parts) > 1 else None
            return ctx.get_by_role(role_name, name=acc_name, exact=False).nth(index)
        elif target_method == "testid":
            return ctx.get_by_test_id(target).nth(index)
        elif target_method == "alt_text":
            return ctx.get_by_alt_text(target, exact=False).nth(index)
        elif target_method == "title":
            return ctx.get_by_title(target, exact=False).nth(index)
        elif target_method == "screen_value":
            if action in [
                "type", "clear_and_type", "type_sequentially",
                "select_dropdown", "upload_file", "select_date", "select_lookup"
            ]:
                return (
                    ctx.get_by_label(target, exact=False)
                    .or_(ctx.get_by_placeholder(target, exact=False))
                    .nth(index)
                )
            return ctx.get_by_text(target, exact=False).nth(index)
        return ctx.get_by_text(target, exact=False).nth(index)

    async def locate_element(self, page, step, wait_for_visible=True):
        ctx = await self.get_target_context(page, step)
        target_method = step.get("target_method", "screen_value").lower()
        target = self.resolve_variables(step.get("target", ""))
        action = step.get("action", "")
        timeout_ms = step.get("timeout_sec", 10) * 1000
        index = step.get("index", 0)
        self_heal = step.get("self_heal", True)
        fallback_target = self.resolve_variables(step.get("fallback_target", ""))

        locator = self._build_locator(ctx, target_method, target, action, index)

        try:
            if wait_for_visible:
                await locator.wait_for(state="visible", timeout=timeout_ms)
            return locator
        except Exception as primary_err:
            if not self_heal:
                raise primary_err

            # AI / Heuristic Self-Healing Strategies
            healed_candidates = []
            if fallback_target:
                healed_candidates.append(ctx.locator(fallback_target).nth(index))
                healed_candidates.append(ctx.get_by_text(fallback_target, exact=False).nth(index))

            clean_name = re.sub(r"[^a-zA-Z0-9 _-]", "", target).strip()
            if clean_name:
                healed_candidates.extend([
                    ctx.get_by_label(clean_name, exact=False).nth(index),
                    ctx.get_by_placeholder(clean_name, exact=False).nth(index),
                    ctx.get_by_text(clean_name, exact=False).nth(index),
                    ctx.locator(f"[name*='{clean_name}' i], [id*='{clean_name}' i], [aria-label*='{clean_name}' i]").nth(index)
                ])

            for cand in healed_candidates:
                try:
                    await cand.wait_for(state="visible", timeout=2000)
                    print(f"     [Self-Healed] Located '{target}' using fallback heuristic")
                    return cand
                except Exception:
                    continue

            raise primary_err

    async def take_screenshot(self, page, tc_id, step_num, status_tag):
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:18]
        ss_path = f"screenshots/{tc_id}_step{step_num}_{status_tag}_{timestamp}.png"
        await page.screenshot(path=ss_path, full_page=False)
        return ss_path

    def connect_database(self, step):
        db_type = self.resolve_variables(step.get("db_type", "mssql")).lower()
        self.db_type = db_type

        if db_type == "sqlite":
            db_path = self.resolve_variables(step.get("database", "test.db"))
            self.db_conn = sqlite3.connect(db_path)
            self.db_conn.row_factory = sqlite3.Row
        elif db_type == "mssql":
            import pyodbc
            conn_str = self.resolve_variables(step.get("connection_string", ""))
            if not conn_str:
                driver = self.resolve_variables(step.get("driver", "{ODBC Driver 17 for SQL Server}"))
                server = self.resolve_variables(step.get("server", "localhost"))
                database = self.resolve_variables(step.get("database", ""))
                username = self.resolve_variables(step.get("username", ""))
                password = self.resolve_variables(step.get("password", ""))
                if username:
                    conn_str = f"DRIVER={driver};SERVER={server};DATABASE={database};UID={username};PWD={password};TrustServerCertificate=yes;"
                else:
                    conn_str = f"DRIVER={driver};SERVER={server};DATABASE={database};Trusted_Connection=yes;TrustServerCertificate=yes;"
            self.db_conn = pyodbc.connect(conn_str)
        elif db_type == "mysql":
            import pymysql
            self.db_conn = pymysql.connect(
                host=self.resolve_variables(step.get("server", "localhost")),
                port=int(step.get("port", 3306)),
                user=self.resolve_variables(step.get("username", "root")),
                password=self.resolve_variables(step.get("password", "")),
                database=self.resolve_variables(step.get("database", "")),
                cursorclass=pymysql.cursors.DictCursor
            )
        elif db_type in ["postgres", "postgresql"]:
            import psycopg2
            import psycopg2.extras
            self.db_conn = psycopg2.connect(
                host=self.resolve_variables(step.get("server", "localhost")),
                port=int(step.get("port", 5432)),
                user=self.resolve_variables(step.get("username", "postgres")),
                password=self.resolve_variables(step.get("password", "")),
                dbname=self.resolve_variables(step.get("database", ""))
            )
        else:
            raise ValueError(f"Unsupported db_type: {db_type}")

    async def execute_steps_list(self, page, context, steps, tc_id, global_ss, report):
        step_index = 0
        while step_index < len(steps):
            st = steps[step_index]
            step_num = st.get("step", step_index + 1)
            action = st.get("action", "").lower()
            target = self.resolve_variables(st.get("target", ""))
            data_val = self.resolve_variables(st.get("data_value", ""))
            wait_sec = st.get("time_sec", st.get("delay_sec", 0.3))
            timeout_ms = st.get("timeout_sec", 10) * 1000
            need_ss = st.get("screenshot", global_ss)
            optional = st.get("optional", False)
            max_retries = st.get("retry", 0)

            print(f"  > Step {step_num}: Action=[{action.upper()}] | Target='{target}'")

            attempt = 0
            while True:
                try:
                    # ================= 1. NAVIGATION & SUB-FLOWS =================
                    if action == "navigate":
                        await page.goto(str(data_val or target), wait_until="domcontentloaded", timeout=30000)
                    elif action == "reload":
                        await page.reload(wait_until="domcontentloaded")
                    elif action == "go_back":
                        await page.go_back()
                    elif action == "go_forward":
                        await page.go_forward()
                    elif action == "call_flow":
                        flow_file = self.resolve_variables(st.get("file", data_val))
                        with open(flow_file, "r", encoding="utf-8") as ff:
                            sub_data = json.load(ff)
                        sub_steps = sub_data.get("steps", sub_data) if isinstance(sub_data, dict) else sub_data
                        ok = await self.execute_steps_list(page, context, sub_steps, f"{tc_id}_sub", global_ss, report)
                        if not ok:
                            raise RuntimeError(f"Sub-flow '{flow_file}' failed")

                    # ================= 2. MOUSE & CLICK ACTIONS =================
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

                    # ================= 3. INPUT, DATE PICKER & LOOKUP =================
                    elif action in ["type", "clear_and_type"]:
                        el = await self.locate_element(page, st)
                        await el.fill(str(data_val))
                    elif action == "type_sequentially":
                        el = await self.locate_element(page, st)
                        await el.press_sequentially(str(data_val), delay=int(st.get("type_delay_ms", 80)))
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

                    elif action == "select_date":
                        date_mode = st.get("date_mode", "auto").lower()
                        el = await self.locate_element(page, st)
                        if date_mode in ["auto", "fill"]:
                            await el.evaluate("node => node.removeAttribute('readonly')")
                            await el.fill(str(data_val))
                            await page.keyboard.press("Tab")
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
                            await el.click()
                            nav_target = self.resolve_variables(st.get("nav_target", ""))
                            nav_clicks = int(st.get("nav_clicks", 0))
                            if nav_target and nav_clicks > 0:
                                nav_step = {
                                    "target": nav_target,
                                    "target_method": st.get("nav_target_method", "css"),
                                }
                                nav_el = await self.locate_element(page, nav_step)
                                for _ in range(nav_clicks):
                                    await nav_el.click()
                                    await asyncio.sleep(0.2)
                            day_target = self.resolve_variables(st.get("day_target", str(data_val)))
                            day_step = {
                                "target": day_target,
                                "target_method": st.get("day_target_method", "screen_value"),
                                "index": st.get("day_index", 0),
                            }
                            day_el = await self.locate_element(page, day_step)
                            await day_el.click()

                    elif action == "select_lookup":
                        trigger_target = self.resolve_variables(st.get("trigger_target", ""))
                        if trigger_target:
                            trig_step = {
                                "target": trigger_target,
                                "target_method": st.get("trigger_target_method", "css"),
                            }
                            trig_el = await self.locate_element(page, trig_step)
                            await trig_el.click()

                        if target:
                            inp_el = await self.locate_element(page, st)
                            await inp_el.click()
                            await inp_el.fill("")
                            await inp_el.press_sequentially(str(data_val), delay=int(st.get("type_delay_ms", 80)))

                        await asyncio.sleep(float(st.get("lookup_wait_sec", 1.2)))
                        select_val = self.resolve_variables(st.get("select_value", str(data_val)))
                        option_target = self.resolve_variables(st.get("option_target", ""))

                        if option_target:
                            opt_step = {
                                "target": option_target,
                                "target_method": st.get("option_target_method", "xpath"),
                                "index": st.get("option_index", 0),
                            }
                        else:
                            opt_step = {
                                "target": select_val,
                                "target_method": "screen_value",
                                "index": st.get("option_index", 0),
                            }
                        opt_el = await self.locate_element(page, opt_step)
                        await opt_el.click()

                    # ================= 4. WEB TABLE / GRID ACTIONS =================
                    elif action == "table_action":
                        table_sel = self.resolve_variables(st.get("target", "table"))
                        search_text = self.resolve_variables(st.get("search_text", data_val))
                        row_action = st.get("row_action", "click_button")
                        btn_text = self.resolve_variables(st.get("button_target", ""))
                        col_index = st.get("column_index")
                        save_var = st.get("save_to", "table_cell_val")

                        row_loc = page.locator(f"{table_sel} tr", has_text=search_text).first
                        await row_loc.wait_for(state="visible", timeout=timeout_ms)

                        if row_action == "click_button":
                            if btn_text:
                                await row_loc.get_by_text(btn_text, exact=False).or_(
                                    row_loc.locator(btn_text)
                                ).first.click()
                            elif col_index is not None:
                                await row_loc.locator("td, th").nth(int(col_index)).click()
                        elif row_action == "store_cell":
                            cell_text = (await row_loc.locator("td, th").nth(int(col_index or 0)).inner_text()).strip()
                            self.variables[save_var] = cell_text
                            print(f"     Stored table cell '{cell_text}' -> {{{{{save_var}}}}}")

                    # ================= 5. KEYBOARD & SCROLLING =================
                    elif action == "press_enter":
                        await page.keyboard.press("Enter")
                    elif action == "press_key":
                        await page.keyboard.press(str(data_val))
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

                    # ================= 6. WAIT & SYNC ACTIONS =================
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

                    # ================= 7. ASSERTIONS & VISUAL DIFF =================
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
                    elif action == "verify_visual_diff":
                        from PIL import Image, ImageChops
                        baseline_name = self.resolve_variables(st.get("baseline", f"{tc_id}_step{step_num}.png"))
                        baseline_path = os.path.join("baselines", baseline_name)
                        curr_path = await self.take_screenshot(page, tc_id, step_num, "VISUAL_CURR")
                        if not os.path.exists(baseline_path):
                            shutil.copy(curr_path, baseline_path)
                            print(f"     Created new visual baseline: {baseline_path}")
                        else:
                            img1 = Image.open(baseline_path).convert("RGB")
                            img2 = Image.open(curr_path).convert("RGB").resize(img1.size)
                            diff = ImageChops.difference(img1, img2)
                            bbox = diff.getbbox()
                            if bbox:
                                diff_path = f"screenshots/{tc_id}_step{step_num}_DIFF.png"
                                diff.save(diff_path)
                                threshold = float(st.get("tolerance", 0.05))
                                non_zero = sum(1 for p in diff.getdata() if p != (0, 0, 0))
                                ratio = non_zero / (img1.width * img1.height)
                                if ratio > threshold:
                                    raise AssertionError(f"Visual diff {ratio:.2%} exceeded {threshold:.2%}. Saved: {diff_path}")

                    # ================= 8. DATABASE ACTIONS =================
                    elif action == "db_connect":
                        self.connect_database(st)
                        print(f"     Connected to {self.db_type} database")
                    elif action == "db_execute":
                        if not self.db_conn:
                            raise RuntimeError("Database not connected. Run 'db_connect' first.")
                        query = self.resolve_variables(st.get("query", data_val))
                        cursor = self.db_conn.cursor()
                        cursor.execute(query)
                        self.db_conn.commit()
                        save_var = st.get("save_rowcount_to", "db_affected_rows")
                        self.variables[save_var] = cursor.rowcount
                        print(f"     Executed SQL (Affected rows: {cursor.rowcount})")
                    elif action == "db_select":
                        if not self.db_conn:
                            raise RuntimeError("Database not connected. Run 'db_connect' first.")
                        query = self.resolve_variables(st.get("query", data_val))
                        cursor = self.db_conn.cursor()
                        cursor.execute(query)
                        row = cursor.fetchone()
                        if not row:
                            raise ValueError(f"DB Select returned 0 rows for: {query}")
                        if isinstance(row, dict):
                            row_dict = row
                        elif hasattr(row, "keys"):
                            row_dict = dict(row)
                        else:
                            cols = [col[0] for col in cursor.description]
                            row_dict = dict(zip(cols, row))
                        save_map = st.get("save_to", {})
                        if save_map:
                            for col_name, var_name in save_map.items():
                                val = row_dict.get(col_name, "")
                                self.variables[var_name] = "" if val is None else str(val).strip()
                                print(f"     DB Stored {col_name}='{self.variables[var_name]}' -> {{{{{var_name}}}}}")
                        else:
                            for k, v in row_dict.items():
                                self.variables[k] = "" if v is None else str(v).strip()

                    # ================= 9. REST API & NETWORK MOCKING =================
                    elif action == "api_request":
                        import requests
                        method = st.get("method", "GET").upper()
                        api_url = self.resolve_variables(st.get("url", data_val))
                        headers = self.resolve_variables(st.get("headers", {}))
                        body = self.resolve_variables(st.get("body", None))
                        resp = requests.request(method, api_url, headers=headers, json=body, timeout=30)
                        expected_status = st.get("expected_status")
                        if expected_status and resp.status_code != int(expected_status):
                            raise AssertionError(f"Expected HTTP {expected_status}, got {resp.status_code}")
                        save_map = st.get("save_to", {})
                        if save_map:
                            resp_json = resp.json()
                            for json_path, var_name in save_map.items():
                                curr = resp_json
                                for part in json_path.split("."):
                                    if isinstance(curr, list) and part.isdigit():
                                        curr = curr[int(part)]
                                    elif isinstance(curr, dict):
                                        curr = curr.get(part)
                                self.variables[var_name] = str(curr)
                                print(f"     API Stored {json_path}='{curr}' -> {{{{{var_name}}}}}")

                    elif action == "mock_api":
                        url_pattern = self.resolve_variables(st.get("url_pattern", target))
                        mock_status = int(st.get("status", 200))
                        mock_body = self.resolve_variables(st.get("body", {"mocked": True}))

                        async def handle_route(route):
                            await route.fulfill(
                                status=mock_status,
                                content_type="application/json",
                                body=json.dumps(mock_body) if isinstance(mock_body, (dict, list)) else str(mock_body),
                            )

                        await page.route(url_pattern, handle_route)

                    # ================= 10. FILE DOWNLOAD, PDF, EXCEL & EMAIL OTP =================
                    elif action == "download_and_verify":
                        el = await self.locate_element(page, st)
                        async with page.expect_download(timeout=timeout_ms) as download_info:
                            await el.click()
                        download = await download_info.value
                        save_name = self.resolve_variables(st.get("save_as", download.suggested_filename))
                        save_path = os.path.join("downloads", save_name)
                        await download.save_as(save_path)
                        self.variables["last_downloaded_file"] = save_path
                        print(f"     Downloaded file: {save_path}")

                    elif action == "verify_pdf":
                        from pypdf import PdfReader
                        pdf_path = self.resolve_variables(st.get("file", "{{last_downloaded_file}}"))
                        expected_text = str(data_val)
                        reader = PdfReader(pdf_path)
                        full_text = "\n".join(p.extract_text() or "" for p in reader.pages)
                        if expected_text not in full_text:
                            raise AssertionError(f"Text '{expected_text}' not found in PDF '{pdf_path}'")

                    elif action == "verify_excel":
                        import openpyxl
                        xl_path = self.resolve_variables(st.get("file", "{{last_downloaded_file}}"))
                        expected_text = str(data_val)
                        wb = openpyxl.load_workbook(xl_path, data_only=True)
                        found = False
                        for sheet in wb.sheetnames:
                            ws = wb[sheet]
                            for row in ws.iter_rows(values_only=True):
                                if any(expected_text in str(cell) for cell in row if cell is not None):
                                    found = True
                                    break
                        if not found:
                            raise AssertionError(f"Text '{expected_text}' not found in Excel '{xl_path}'")

                    elif action == "read_email_otp":
                        imap_server = self.resolve_variables(st.get("imap_server", "imap.gmail.com"))
                        email_user = self.resolve_variables(st.get("email", ""))
                        email_pass = self.resolve_variables(st.get("password", ""))
                        subject_filter = self.resolve_variables(st.get("subject_contains", ""))
                        otp_regex = st.get("regex", r"\b(\d{4,6})\b")
                        save_var = st.get("save_to", "email_otp")

                        mail = imaplib.IMAP4_SSL(imap_server)
                        mail.login(email_user, email_pass)
                        mail.select("inbox")
                        status, messages = mail.search(None, "ALL")
                        mail_ids = messages[0].split()
                        otp_found = None
                        for m_id in reversed(mail_ids[-5:]):
                            _, msg_data = mail.fetch(m_id, "(RFC822)")
                            msg = email.message_from_bytes(msg_data[0][1])
                            subj = str(msg.get("Subject", ""))
                            if subject_filter and subject_filter.lower() not in subj.lower():
                                continue
                            body_text = ""
                            if msg.is_multipart():
                                for part in msg.walk():
                                    if part.get_content_type() == "text/plain":
                                        body_text += part.get_payload(decode=True).decode(errors="ignore")
                            else:
                                body_text = msg.get_payload(decode=True).decode(errors="ignore")
                            match = re.search(otp_regex, body_text)
                            if match:
                                otp_found = match.group(1) if match.groups() else match.group(0)
                                break
                        mail.logout()
                        if not otp_found:
                            raise ValueError("OTP not found in recent emails")
                        self.variables[save_var] = otp_found
                        print(f"     Extracted Email OTP '{otp_found}' -> {{{{{save_var}}}}}")

                    # ================= 11. STORAGE, AUTH, TABS, CUSTOM SCRIPT & DECISION =================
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
                    elif action == "save_auth":
                        auth_file = self.resolve_variables(st.get("file", "auth_states/default_auth.json"))
                        await context.storage_state(path=auth_file)
                        print(f"     Saved auth session state to {auth_file}")
                    elif action == "set_storage":
                        key = self.resolve_variables(st.get("key", target))
                        val = self.resolve_variables(str(data_val))
                        await page.evaluate("([k, v]) => localStorage.setItem(k, v)", [key, val])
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
                        res = await page.evaluate(str(data_val))
                        if st.get("save_to"):
                            self.variables[st["save_to"]] = str(res)
                    elif action == "custom_script":
                        script_path = self.resolve_variables(st.get("script_path", ""))
                        func_name = st.get("function", "run")
                        spec = importlib.util.spec_from_file_location("custom_mod", script_path)
                        mod = importlib.util.module_from_spec(spec)
                        spec.loader.exec_module(mod)
                        fn = getattr(mod, func_name)
                        res = fn(self.variables, st)
                        if st.get("save_to"):
                            self.variables[st["save_to"]] = str(res)
                    elif action == "screenshot":
                        await self.take_screenshot(page, tc_id, step_num, "MANUAL")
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
                            return outcome == "PASS"
                        elif outcome == "SKIP_NEXT":
                            step_index += 1
                    else:
                        raise ValueError(f"Unknown action: '{action}'")

                    print(f"     OK: {action}")
                    if action != "wait" and wait_sec > 0:
                        await asyncio.sleep(wait_sec)

                    log_entry = {"step": step_num, "action": action, "result": "OK"}
                    if need_ss and action != "screenshot":
                        log_entry["screenshot"] = await self.take_screenshot(page, tc_id, step_num, "PASS")
                    report["steps_log"].append(log_entry)
                    break

                except Exception as step_err:
                    attempt += 1
                    if attempt <= max_retries:
                        print(f"     Retrying Step {step_num} ({attempt}/{max_retries})...")
                        await asyncio.sleep(1.5)
                        continue

                    err_msg = str(step_err).splitlines()[0] if str(step_err) else "Unknown error"
                    if optional:
                        print(f"     SKIPPED (Optional): {err_msg}")
                        report["steps_log"].append({
                            "step": step_num, "action": action, "result": "SKIPPED", "error": err_msg
                        })
                        break
                    else:
                        print(f"     FAILED: {err_msg}")
                        log_entry = {
                            "step": step_num, "action": action, "result": "FAILED", "error": err_msg
                        }
                        if need_ss:
                            log_entry["screenshot"] = await self.take_screenshot(page, tc_id, step_num, "FAIL")
                        report["status"] = "FAILED"
                        report["steps_log"].append(log_entry)
                        return False

            step_index += 1
        return True

    async def execute_test_case(self, test_json):
        start_time = time.time()
        tc_id = test_json.get("test_case_id", "TC-01")
        tc_name = test_json.get("test_case_name", "Dynamic Test")
        url = self.resolve_variables(test_json.get("url", ""))
        steps = test_json.get("steps", [])
        global_ss = test_json.get("screenshot", False)
        record_video = test_json.get("record_video", False)
        record_trace = test_json.get("record_trace", False)
        device_name = test_json.get("device")
        load_auth = self.resolve_variables(test_json.get("load_auth", ""))

        print("\n==========================================")
        print(f"STARTING: [{tc_id}] {tc_name}")
        print(f"URL: {url}")
        print("==========================================")

        ctx_kwargs = {"accept_downloads": True}
        if device_name and device_name in self.p.devices:
            ctx_kwargs.update(self.p.devices[device_name])
        else:
            ctx_kwargs["viewport"] = test_json.get("viewport", {"width": 1280, "height": 720})

        if record_video:
            ctx_kwargs["record_video_dir"] = "videos"

        if load_auth and os.path.exists(load_auth):
            ctx_kwargs["storage_state"] = load_auth

        context = await self.browser.new_context(**ctx_kwargs)

        if record_trace:
            await context.tracing.start(screenshots=True, snapshots=True, sources=True)

        if test_json.get("offline", False):
            await context.set_offline(True)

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
            "duration_sec": 0,
            "extracted_variables": self.variables,
            "steps_log": [],
        }

        try:
            if url:
                await page.goto(url, wait_until="domcontentloaded", timeout=30000)

            await self.execute_steps_list(page, context, steps, tc_id, global_ss, report)

        except Exception as e:
            print(f"Critical Error: {e}")
            report["status"] = "FAILED"
            report["error"] = str(e)

        finally:
            if record_trace:
                trace_path = f"traces/{tc_id}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"
                await context.tracing.stop(path=trace_path)
                report["trace_file"] = trace_path

            video_path = None
            if record_video and page.video:
                try:
                    video_path = await page.video.path()
                except Exception:
                    pass

            if self.db_conn:
                try:
                    self.db_conn.close()
                except Exception:
                    pass

            await asyncio.sleep(0.5)
            await context.close()

            if video_path:
                report["video_file"] = str(video_path)

            report["duration_sec"] = round(time.time() - start_time, 2)
            print(f"\nRESULT [{tc_id}]: {report['status']} ({report['duration_sec']}s)")

        return report


def generate_html_report(reports, out_path="reports/test_report.html"):
    total = len(reports)
    passed = sum(1 for r in reports if r.get("status") == "PASSED")
    failed = total - passed

    rows_html = ""
    for r in reports:
        status = r.get("status", "UNKNOWN")
        badge_color = "#16a34a" if status == "PASSED" else "#dc2626"
        steps_html = "<ul>"
        for s in r.get("steps_log", []):
            ss_link = ""
            if s.get("screenshot") and os.path.exists(s["screenshot"]):
                with open(s["screenshot"], "rb") as img_f:
                    b64 = base64.b64encode(img_f.read()).decode("utf-8")
                ss_link = f'<br><img src="data:image/png;base64,{b64}" style="max-width:420px;border:1px solid #ccc;margin-top:6px;border-radius:4px;"/>'
            err_txt = f' <span style="color:#dc2626;">({s["error"]})</span>' if s.get("error") else ""
            steps_html += f"<li>Step {s['step']} [<b>{s['action']}</b>]: {s['result']}{err_txt}{ss_link}</li>"
        steps_html += "</ul>"

        rows_html += f"""
        <div style="border:1px solid #e5e7eb;border-radius:8px;padding:16px;margin-bottom:16px;background:#fff;">
            <div style="display:flex;justify-content:space-between;align-items:center;">
                <h3 style="margin:0;">[{r['test_case_id']}] {r['test_case_name']}</h3>
                <span style="background:{badge_color};color:#fff;padding:4px 12px;border-radius:12px;font-weight:bold;">
                    {status} ({r.get('duration_sec', 0)}s)
                </span>
            </div>
            <div style="margin-top:10px;">{steps_html}</div>
        </div>
        """

    html = f"""<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><title>Automation Execution Report</title></head>
<body style="font-family:Segoe UI,Arial,sans-serif;background:#f3f4f6;padding:24px;color:#111827;">
    <div style="max-width:1000px;margin:auto;">
        <h1>Dynamic Automation Execution Report</h1>
        <p>Generated on: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</p>
        <div style="display:flex;gap:16px;margin-bottom:24px;">
            <div style="background:#fff;padding:16px;border-radius:8px;flex:1;text-align:center;"><h2>{total}</h2><div>Total Tests</div></div>
            <div style="background:#dcfce7;padding:16px;border-radius:8px;flex:1;text-align:center;color:#166534;"><h2>{passed}</h2><div>Passed</div></div>
            <div style="background:#fee2e2;padding:16px;border-radius:8px;flex:1;text-align:center;color:#991b1b;"><h2>{failed}</h2><div>Failed</div></div>
        </div>
        {rows_html}
    </div>
</body>
</html>"""

    with open(out_path, "w", encoding="utf-8") as hf:
        hf.write(html)
    print(f"HTML Dashboard Report saved to {out_path}")


def send_webhook_alert(webhook_url, reports):
    if not webhook_url:
        return
    try:
        import requests
        total = len(reports)
        passed = sum(1 for r in reports if r.get("status") == "PASSED")
        failed = total - passed
        msg = f"Automation Run Completed | Total: {total} | Passed: {passed} | Failed: {failed}"
        requests.post(webhook_url, json={"text": msg, "content": msg}, timeout=10)
        print("Webhook notification sent.")
    except Exception as e:
        print(f"Webhook alert skipped: {e}")


def load_data_driven_rows(file_path):
    ext = os.path.splitext(file_path)[1].lower()
    if ext == ".csv":
        with open(file_path, "r", encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))
    elif ext in [".xlsx", ".xls"]:
        import openpyxl
        wb = openpyxl.load_workbook(file_path, data_only=True)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            return []
        headers = [str(h) for h in rows[0]]
        return [dict(zip(headers, r)) for r in rows[1:] if any(r)]
    return []


async def run_single_tc(p, browser, tc, config):
    engine = DynamicAutomationEngine(p, browser, config)
    return await engine.execute_test_case(tc)


async def main():
    payload_file = sys.argv[1] if len(sys.argv) > 1 else "test_payload.json"
    with open(payload_file, "r", encoding="utf-8") as f:
        raw_payload = json.load(f)

    config = raw_payload.get("config", {}) if isinstance(raw_payload, dict) else {}
    if isinstance(raw_payload, dict) and "test_cases" in raw_payload:
        base_cases = raw_payload["test_cases"]
    elif isinstance(raw_payload, list):
        base_cases = raw_payload
    else:
        base_cases = [raw_payload]

    # Expand Data-Driven Test Cases (Excel / CSV)
    expanded_cases = []
    for tc in base_cases:
        data_file = tc.get("data_file")
        if data_file and os.path.exists(data_file):
            rows = load_data_driven_rows(data_file)
            for idx, row in enumerate(rows, start=1):
                tc_copy = json.loads(json.dumps(tc))
                tc_copy["test_case_id"] = f"{tc.get('test_case_id', 'TC')}_Row{idx}"
                tc_str = json.dumps(tc_copy)
                for k, v in row.items():
                    tc_str = tc_str.replace(f"{{{{{k}}}}}", "" if v is None else str(v))
                expanded_cases.append(json.loads(tc_str))
        else:
            expanded_cases.append(tc)

    headless = config.get("headless", False)
    parallel_limit = int(config.get("parallel_browsers", 1))
    webhook_url = config.get("webhook_url", "")

    all_reports = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=headless,
            args=["--disable-dev-shm-usage", "--no-sandbox"],
        )

        if parallel_limit > 1:
            sem = asyncio.Semaphore(parallel_limit)

            async def sem_task(tc):
                async with sem:
                    return await run_single_tc(p, browser, tc, config)

            all_reports = await asyncio.gather(*(sem_task(tc) for tc in expanded_cases))
        else:
            for tc in expanded_cases:
                res = await run_single_tc(p, browser, tc, config)
                all_reports.append(res)

        await browser.close()

    with open("reports/test_report.json", "w", encoding="utf-8") as rf:
        json.dump(all_reports, rf, indent=4, ensure_ascii=False)
    print("\nJSON Report saved to reports/test_report.json")

    generate_html_report(all_reports, "reports/test_report.html")
    send_webhook_alert(webhook_url, all_reports)

    # Exit with code 1 if any test failed (CI/CD & Task Scheduler friendly)
    if any(r.get("status") != "PASSED" for r in all_reports):
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
