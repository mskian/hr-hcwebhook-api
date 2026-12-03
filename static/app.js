"use strict";

(() => {
    const REQUEST_TIMEOUT_MS = 8000;

    const MIN_BPM = 20;
    const MAX_BPM = 250;

    const RECENT_LIMIT = 20;

    const TOAST_MS = 2400;

    const RHR_RING_MIN = 40;
    const RHR_RING_MAX = 100;

    const IST_TIME_ZONE = "Asia/Kolkata";

    const DEFAULT_SLEEP_START = "10:45 PM";
    const DEFAULT_SLEEP_END = "06:00 AM";
    const MIN_SLEEP_WINDOW_MINUTES = 15;
    const SLEEP_STORAGE_KEY = "heart_rhr_sleep_window_12h_v2";
    const TIME_12H_RE = /^(0?[1-9]|1[0-2]):([0-5]\d)\s*(AM|PM)$/i;

    const dayKeyFormatter = new Intl.DateTimeFormat("en-CA", {
        timeZone: IST_TIME_ZONE,
        year: "numeric",
        month: "2-digit",
        day: "2-digit"
    });

    const clockFormatter = new Intl.DateTimeFormat("en-US", {
        timeZone: IST_TIME_ZONE,
        hour: "2-digit",
        minute: "2-digit",
        hour12: true
    });

    const clockSecondsFormatter = new Intl.DateTimeFormat("en-US", {
        timeZone: IST_TIME_ZONE,
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
        hour12: true
    });

    const weekdayDateFormatter = new Intl.DateTimeFormat("en-IN", {
        timeZone: IST_TIME_ZONE,
        weekday: "long",
        day: "numeric",
        month: "long"
    });

    const shortWeekdayFormatter = new Intl.DateTimeFormat("en-IN", {
        timeZone: IST_TIME_ZONE,
        weekday: "short"
    });

    const el = Object.freeze({
        body:             document.body,
        bpm:              document.getElementById("latestBpm"),
        time:             document.getElementById("latestTime"),
        status:           document.getElementById("statusText"),
        headerDate:       document.getElementById("headerDate"),

        connection:       document.getElementById("connectionText"),

        refresh:          document.getElementById("refreshBtn"),
        toast:            document.getElementById("toast"),

        rhrValue:         document.getElementById("rhrValue"),
        rhrMeta:          document.getElementById("rhrMeta"),
        rhrRingFill:      document.getElementById("rhrRingFill"),
        sleepStartHour:   document.getElementById("sleepStartHour"),
        sleepStartMin:    document.getElementById("sleepStartMin"),
        sleepStartPeriod: document.getElementById("sleepStartPeriod"),
        sleepEndHour:     document.getElementById("sleepEndHour"),
        sleepEndMin:      document.getElementById("sleepEndMin"),
        sleepEndPeriod:   document.getElementById("sleepEndPeriod"),
        applySleep:       document.getElementById("applySleepBtn"),
        resetSleep:       document.getElementById("resetSleepBtn"),

        historyMeta:      document.getElementById("historyMeta"),
        historySpark:     document.getElementById("historySpark"),
        historyList:      document.getElementById("historyList"),
        historyEmpty:     document.getElementById("historyEmpty")
    });

    let isRefreshing = false;
    let toastTimerId = null;

    const pad2 = (n) => String(n).padStart(2, "0");

    const parse12hTime = (value) => {
        if (typeof value !== "string") return null;
        const match = TIME_12H_RE.exec(value.trim());
        if (!match) return null;
        const hour12 = Number(match[1]);
        const minute = Number(match[2]);
        const period = match[3].toUpperCase();
        let hour24 = hour12 % 12;
        if (period === "PM") hour24 += 12;
        return {
            hour: pad2(hour12),
            minute: pad2(minute),
            period,
            totalMinutes: hour24 * 60 + minute,
            canonical: `${pad2(hour12)}:${pad2(minute)} ${period}`
        };
    };

    const getWindowDurationMinutes = (startObj, endObj) => {
        if (startObj.totalMinutes < endObj.totalMinutes) {
            return endObj.totalMinutes - startObj.totalMinutes;
        }
        return (1440 - startObj.totalMinutes) + endObj.totalMinutes;
    };

    const validateSleepPair = (startStr, endStr) => {
        const startObj = parse12hTime(startStr);
        const endObj = parse12hTime(endStr);
        if (!startObj || !endObj) {
            return { ok: false, error: "Use valid 12-hour AM/PM times" };
        }
        if (startObj.totalMinutes === endObj.totalMinutes) {
            return { ok: false, error: "Sleep and wake times must be different" };
        }
        const duration = getWindowDurationMinutes(startObj, endObj);
        if (duration < MIN_SLEEP_WINDOW_MINUTES) {
            return {
                ok: false,
                error: `Sleep window must be at least ${MIN_SLEEP_WINDOW_MINUTES} minutes`
            };
        }
        return { ok: true, start: startObj.canonical, end: endObj.canonical };
    };

    const loadSleepWindow = () => {
        try {
            const raw = window.localStorage.getItem(SLEEP_STORAGE_KEY);
            if (raw) {
                const parsed = JSON.parse(raw);
                if (parsed) {
                    const checked = validateSleepPair(parsed.start, parsed.end);
                    if (checked.ok) {
                        return { start: checked.start, end: checked.end };
                    }
                }
            }
        } catch (_) {}
        return { start: DEFAULT_SLEEP_START, end: DEFAULT_SLEEP_END };
    };

    const saveSleepWindow = (start, end) => {
        try {
            window.localStorage.setItem(
                SLEEP_STORAGE_KEY,
                JSON.stringify({ start, end })
            );
        } catch (_) {}
    };

    let sleepWindow = loadSleepWindow();

    const populateSelectRange = (selectEl, min, max) => {
        if (!selectEl) return;
        const frag = document.createDocumentFragment();
        for (let i = min; i <= max; i += 1) {
            const opt = document.createElement("option");
            const val = pad2(i);
            opt.value = val;
            opt.textContent = val;
            frag.appendChild(opt);
        }
        selectEl.replaceChildren(frag);
    };

    const initSleepPickers = () => {
        populateSelectRange(el.sleepStartHour, 1, 12);
        populateSelectRange(el.sleepStartMin, 0, 59);
        populateSelectRange(el.sleepEndHour, 1, 12);
        populateSelectRange(el.sleepEndMin, 0, 59);
    };

    const syncSleepInputs = () => {
        const startObj = parse12hTime(sleepWindow.start) || parse12hTime(DEFAULT_SLEEP_START);
        const endObj = parse12hTime(sleepWindow.end) || parse12hTime(DEFAULT_SLEEP_END);

        if (el.sleepStartHour) el.sleepStartHour.value = startObj.hour;
        if (el.sleepStartMin) el.sleepStartMin.value = startObj.minute;
        if (el.sleepStartPeriod) el.sleepStartPeriod.value = startObj.period;

        if (el.sleepEndHour) el.sleepEndHour.value = endObj.hour;
        if (el.sleepEndMin) el.sleepEndMin.value = endObj.minute;
        if (el.sleepEndPeriod) el.sleepEndPeriod.value = endObj.period;

        if (el.resetSleep) {
            const isDefault =
                sleepWindow.start === DEFAULT_SLEEP_START &&
                sleepWindow.end === DEFAULT_SLEEP_END;
            el.resetSleep.disabled = isDefault;
        }
    };

    const setText = (node, value) => {
        if (node) node.textContent = String(value);
    };

    const showToast = (message) => {
        if (!el.toast) return;
        setText(el.toast, message);
        el.toast.classList.add("show");
        window.clearTimeout(toastTimerId);
        toastTimerId = window.setTimeout(
            () => el.toast.classList.remove("show"),
            TOAST_MS
        );
    };

    const toEpochMs = (recordOrValue) => {
        if (recordOrValue && typeof recordOrValue === "object") {
            const sec = Number(recordOrValue.recorded_at_epoch);
            if (Number.isFinite(sec) && sec > 0) {
                return sec * 1000;
            }
            recordOrValue = recordOrValue.recorded_at;
        }
        if (typeof recordOrValue === "number" && Number.isFinite(recordOrValue)) {
            return recordOrValue > 1e11 ? recordOrValue : recordOrValue * 1000;
        }
        if (typeof recordOrValue !== "string") return Number.NaN;
        const parsed = Date.parse(recordOrValue.replace(/\s+IST$/i, " GMT+0530"));
        return Number.isFinite(parsed) ? parsed : Number.NaN;
    };

    const isValidBpm = (value) => {
        const n = Number(value);
        return Number.isFinite(n) && n >= MIN_BPM && n <= MAX_BPM;
    };

    const format12hClock = (date) =>
        clockFormatter.format(date).replace(/\b(am|pm)\b/gi, (m) => m.toUpperCase());

    const format12hClockSeconds = (date) =>
        clockSecondsFormatter.format(date).replace(/\b(am|pm)\b/gi, (m) => m.toUpperCase());

    const formatDateTime = (recordOrValue) => {
        const epoch = toEpochMs(recordOrValue);
        if (!Number.isFinite(epoch)) return "Measurement time unavailable";

        const measured  = new Date(epoch);
        const now       = new Date();
        const oneDayMs  = 24 * 60 * 60 * 1000;

        const measuredKey  = dayKeyFormatter.format(measured);
        const todayKey     = dayKeyFormatter.format(now);
        const yesterdayKey = dayKeyFormatter.format(
            new Date(now.getTime() - oneDayMs)
        );

        const time = format12hClock(measured);

        let day;
        if (measuredKey === todayKey)          day = "Today";
        else if (measuredKey === yesterdayKey) day = "Yesterday";
        else                                   day = weekdayDateFormatter.format(measured);

        return `Measured ${day} at ${time} IST`;
    };

    const formatShortTime = (recordOrValue) => {
        const epoch = toEpochMs(recordOrValue);
        if (!Number.isFinite(epoch)) return "--:-- --";

        const measured = new Date(epoch);
        const now      = new Date();
        const measuredKey = dayKeyFormatter.format(measured);
        const todayKey    = dayKeyFormatter.format(now);

        if (measuredKey === todayKey) {
            return format12hClockSeconds(measured);
        }

        return `${shortWeekdayFormatter.format(measured)} ${format12hClock(measured)}`;
    };

    const formatHeaderDate = () =>
        weekdayDateFormatter.format(new Date());

    const fetchJSON = async (path) => {
        const controller = new AbortController();
        const timeoutId = window.setTimeout(
            () => controller.abort(), REQUEST_TIMEOUT_MS
        );

        try {
            const response = await fetch(path, {
                method: "GET",
                cache: "no-store",
                credentials: "same-origin",
                redirect: "error",
                referrerPolicy: "no-referrer",
                headers: { Accept: "application/json" },
                signal: controller.signal
            });

            const type = response.headers.get("content-type") || "";
            const isJson = type.toLowerCase().includes("application/json");
            const payload = isJson ? await response.json() : null;

            if (!response.ok) {
                const msg =
                    payload && typeof payload.message === "string"
                        ? payload.message
                        : `Request failed (${response.status})`;
                throw new Error(msg);
            }

            if (payload === null || typeof payload !== "object") {
                throw new Error("Malformed response");
            }

            return payload;
        } finally {
            window.clearTimeout(timeoutId);
        }
    };

    const updateRhrRing = (value) => {
        if (!el.rhrRingFill) return;

        const circumference = 2 * Math.PI * 15.5;
        const clamped = Math.max(RHR_RING_MIN, Math.min(RHR_RING_MAX, value));
        const ratio = (clamped - RHR_RING_MIN) / (RHR_RING_MAX - RHR_RING_MIN);

        const filled = (1 - ratio) * circumference;

        el.rhrRingFill.style.strokeDasharray =
            `${filled.toFixed(2)} ${circumference.toFixed(2)}`;
    };

    const renderEmpty = () => {
        setText(el.bpm, "--");
        setText(el.time, "No readings received yet");
        setText(el.connection, "Waiting for the watch to sync");
        setText(el.status, "Live");
    };

    const renderRhr = (payload) => {
        const details = payload?.resting_heart_rate_details;
        const rawValue = payload?.resting_heart_rate ?? details?.resting_heart_rate;
        const value = rawValue == null ? Number.NaN : Number(rawValue);

        const activeStart =
            details?.sleep_start ||
            payload?.sleep_window?.start ||
            sleepWindow.start;
        const activeEnd =
            details?.sleep_end ||
            payload?.sleep_window?.end ||
            sleepWindow.end;
        const sleepRangeLabel = `${activeStart} – ${activeEnd} IST`;

        if (!Number.isFinite(value) || value < MIN_BPM || value > MAX_BPM) {
            setText(el.rhrValue, "--");
            setText(el.rhrMeta, `No sleep readings in ${sleepRangeLabel}`);
            updateRhrRing(RHR_RING_MIN);
            return;
        }

        setText(el.rhrValue, Math.round(value));
        updateRhrRing(value);

        const sleepMins =
            details?.sleep_minutes_analyzed == null
                ? Number.NaN
                : Number(details.sleep_minutes_analyzed);
        const sessions =
            details?.sessions_analyzed == null
                ? Number.NaN
                : Number(details.sessions_analyzed);
        const rawHours = payload?.rhr_window_hours;
        const hours = rawHours == null ? Number.NaN : Number(rawHours);
        const windowLabel = Number.isFinite(hours) && hours > 0
            ? `last ${hours}h`
            : "recent window";

        if (Number.isFinite(sleepMins) && sleepMins > 0) {
            const sessionText =
                Number.isFinite(sessions) && sessions > 0
                    ? ` · ${sessions} ${sessions === 1 ? "session" : "sessions"}`
                    : "";
            setText(
                el.rhrMeta,
                `${sleepMins} sleep min${sessionText} · ${sleepRangeLabel} · ${windowLabel}`
            );
        } else {
            setText(el.rhrMeta, `${sleepRangeLabel} · ${windowLabel}`);
        }
    };

    const loadLatest = async () => {
        const params = new URLSearchParams({
            sleep_start: sleepWindow.start,
            sleep_end: sleepWindow.end
        });
        const payload = await fetchJSON(`/api/latest?${params.toString()}`);
        const data    = payload.data;

        renderRhr(payload);

        if (data === null || typeof data !== "object") {
            renderEmpty();
            return;
        }

        const bpm = Number(data.bpm);
        if (!isValidBpm(bpm)) {
            setText(el.bpm, "--");
            setText(el.time, "Last reading was out of range and was ignored");
            setText(el.connection, "Reading rejected");
            setText(el.status, "Live");
            return;
        }

        setText(el.bpm, Math.round(bpm));
        setText(el.time, formatDateTime(data));
        setText(el.connection, "Receiving readings");
        setText(el.status, "Live");
    };

    const renderSpark = (recordsChronological) => {
        if (!el.historySpark) return;

        el.historySpark.replaceChildren();
        if (!recordsChronological.length) return;

        const values = recordsChronological
            .map((r) => Number(r.bpm))
            .filter((v) => isValidBpm(v));

        if (!values.length) return;

        const min = Math.min(...values);
        const max = Math.max(...values);
        const range = Math.max(max - min, 1);

        const frag = document.createDocumentFragment();

        recordsChronological.forEach((record) => {
            const bpm = Number(record.bpm);
            if (!isValidBpm(bpm)) return;

            const bar = document.createElement("span");
            bar.className = "spark-bar";

            const ratio  = (bpm - min) / range;
            const height = 22 + ratio * 78;

            bar.style.height = `${height.toFixed(1)}%`;
            bar.title = `${Math.round(bpm)} BPM · ${formatShortTime(record)} IST`;

            frag.appendChild(bar);
        });

        el.historySpark.appendChild(frag);
    };

    const renderHistoryList = (recordsNewestFirst) => {
        if (!el.historyList) return;

        el.historyList.setAttribute("aria-busy", "false");
        el.historyList.replaceChildren();

        if (!recordsNewestFirst.length) {
            if (el.historyEmpty) el.historyEmpty.hidden = false;
            setText(el.historyMeta, "0 readings");
            return;
        }

        if (el.historyEmpty) el.historyEmpty.hidden = true;

        const frag = document.createDocumentFragment();
        let previousBpm = null;

        recordsNewestFirst.forEach((record) => {
            const bpm = Number(record.bpm);
            if (!isValidBpm(bpm)) return;

            const li = document.createElement("li");
            li.className = "history-item";

            const time = document.createElement("span");
            time.className = "history-time";
            time.textContent = formatShortTime(record);

            const tz = document.createElement("span");
            tz.className = "history-tz";
            tz.textContent = " IST";
            time.appendChild(tz);

            const bpmCell = document.createElement("span");
            bpmCell.className = "history-bpm";
            bpmCell.textContent = String(Math.round(bpm));

            const unit = document.createElement("span");
            unit.className = "history-bpm-unit";
            unit.textContent = "BPM";
            bpmCell.appendChild(unit);

            const delta = document.createElement("span");
            delta.className = "history-delta";

            if (previousBpm !== null) {
                const diff = bpm - previousBpm;
                if (Math.abs(diff) >= 1) {
                    delta.textContent = `${diff > 0 ? "+" : ""}${diff.toFixed(0)}`;
                } else {
                    delta.textContent = "0";
                }
            } else {
                delta.textContent = "—";
            }

            previousBpm = bpm;

            li.append(time, bpmCell, delta);
            frag.appendChild(li);
        });

        el.historyList.appendChild(frag);
        setText(
            el.historyMeta,
            `${recordsNewestFirst.length} reading${recordsNewestFirst.length === 1 ? "" : "s"} · IST`
        );
    };

    const loadRecent = async () => {
        const payload = await fetchJSON(`/api/recent?limit=${RECENT_LIMIT}`);

        const raw = Array.isArray(payload.data) ? payload.data : [];

        const safe = raw
            .filter((r) => r && typeof r === "object")
            .sort(
                (a, b) =>
                    (Number(b.recorded_at_epoch) || 0) -
                    (Number(a.recorded_at_epoch) || 0)
            )
            .slice(0, RECENT_LIMIT);

        renderSpark(safe.slice().reverse());
        renderHistoryList(safe);
    };

    const setControlsBusy = (busy) => {
        if (el.refresh) {
            el.refresh.disabled = busy;
            el.refresh.classList.toggle("is-loading", busy);
        }
        const inputs = [
            el.applySleep,
            el.sleepStartHour,
            el.sleepStartMin,
            el.sleepStartPeriod,
            el.sleepEndHour,
            el.sleepEndMin,
            el.sleepEndPeriod
        ];
        inputs.forEach((node) => {
            if (node) node.disabled = busy;
        });
        if (el.resetSleep) {
            const isDefault =
                sleepWindow.start === DEFAULT_SLEEP_START &&
                sleepWindow.end === DEFAULT_SLEEP_END;
            el.resetSleep.disabled = busy || isDefault;
        }
    };

    async function refresh(announce, toastMessage) {
        if (isRefreshing) return;
        isRefreshing = true;
        setControlsBusy(true);

        if (el.historyList && !el.historyList.childElementCount) {
            el.historyList.setAttribute("aria-busy", "true");
        }

        try {
            const [latestResult, recentResult] = await Promise.allSettled([
                loadLatest(),
                loadRecent()
            ]);

            if (latestResult.status === "rejected") {
                throw latestResult.reason;
            }

            if (recentResult.status === "rejected") {
                setText(el.historyMeta, "Could not load");
                if (el.historyEmpty) {
                    el.historyEmpty.hidden = false;
                    el.historyEmpty.textContent =
                        "Could not load recent readings.";
                }
            }

            if (announce) showToast(toastMessage || "Updated");
        } catch (error) {
            setText(el.bpm, "--");
            setText(el.time, "Could not reach the dashboard service");
            setText(el.connection, "Connection lost");
            setText(el.status, "Offline");
            setText(el.rhrValue, "--");
            setText(el.rhrMeta, "Offline");
            updateRhrRing(RHR_RING_MIN);

            if (el.historyList) {
                el.historyList.setAttribute("aria-busy", "false");
                el.historyList.replaceChildren();
            }

            if (el.historyEmpty) {
                el.historyEmpty.hidden = false;
                el.historyEmpty.textContent = "Could not load recent readings.";
            }

            if (el.historySpark) el.historySpark.replaceChildren();
            setText(el.historyMeta, "Offline");

            if (announce) showToast(error?.message || "Could not load readings");
        } finally {
            isRefreshing = false;
            setControlsBusy(false);
        }
    }

    const readSelectedSleepWindow = () => {
        const start = `${el.sleepStartHour?.value || ""}:${el.sleepStartMin?.value || ""} ${el.sleepStartPeriod?.value || ""}`;
        const end = `${el.sleepEndHour?.value || ""}:${el.sleepEndMin?.value || ""} ${el.sleepEndPeriod?.value || ""}`;
        return validateSleepPair(start, end);
    };

    const applyCustomSleepWindow = () => {
        const result = readSelectedSleepWindow();
        if (!result.ok) {
            showToast(result.error);
            return;
        }

        sleepWindow = { start: result.start, end: result.end };
        saveSleepWindow(result.start, result.end);
        syncSleepInputs();
        refresh(true, `RHR updated (${result.start} – ${result.end} IST)`);
    };

    const resetSleepWindow = () => {
        sleepWindow = { start: DEFAULT_SLEEP_START, end: DEFAULT_SLEEP_END };
        saveSleepWindow(sleepWindow.start, sleepWindow.end);
        syncSleepInputs();
        refresh(true, "Reset to default sleep window");
    };

    const start = () => {
        setText(el.headerDate, formatHeaderDate());
        initSleepPickers();
        syncSleepInputs();

        if (el.refresh) {
            el.refresh.addEventListener("click", () => refresh(true));
        }

        if (el.applySleep) {
            el.applySleep.addEventListener("click", applyCustomSleepWindow);
        }

        if (el.resetSleep) {
            el.resetSleep.addEventListener("click", resetSleepWindow);
        }

        refresh(false);
    };

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", start, { once: true });
    } else {
        start();
    }
})();
