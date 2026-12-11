const key = "infinite-canvas:doubao-video-preferences";
function reusablePreferences(value = {}) {
    const { size, seconds, managerCanvasModel, managerCanvasNoWatermark } = value;
    const preferences = {};
    if (size && ["16:9", "9:16", "1:1"].includes(size))
        preferences.size = size;
    if (seconds && /^(?:[4-9]|1[0-5])$/.test(seconds))
        preferences.seconds = seconds;
    if (managerCanvasModel && ["Seedance 2.0 Mini", "Seedance 2.0 Fast", "Seedance 2.0"].includes(managerCanvasModel))
        preferences.managerCanvasModel = managerCanvasModel;
    if (typeof managerCanvasNoWatermark === "boolean")
        preferences.managerCanvasNoWatermark = managerCanvasNoWatermark;
    return preferences;
}
function savedPreferences() {
    try {
        return reusablePreferences(JSON.parse(localStorage.getItem(key) || "{}") ?? {});
    }
    catch {
        return {};
    }
}
export function newDoubaoVideoPreferences() {
    return { ...savedPreferences(), managerCanvasQuality: "720p" };
}
export function rememberDoubaoVideoPreferences(patch) {
    const selected = reusablePreferences(patch);
    if (!Object.keys(selected).length)
        return;
    try {
        localStorage.setItem(key, JSON.stringify({ ...savedPreferences(), ...selected }));
    }
    catch {
        // The current node can still use the selected settings if storage is unavailable.
    }
}
