const plugin = require("@opencode/plugin");
const ui = require("@opencode/ui");

function prose(text) {
    return text.replace(/\r/g, "")
        .replace(/^ {0,3}(\x60{3,}|~{3,})[^\n]*\n[\s\S]*?(?:^ {0,3}\1[ \t]*$|(?![\s\S]))/gm, "\n")
        .replace(/^(?: {4}|\t).*$/gm, "")
        .replace(/!\[[^\]]*\]\([^)]*\)/g, "")
        .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
        .replace(/<?https?:\/\/[^\s<>]+>?/gi, "")
        .replace(/^\s*(?:[-*_ ]{3,}|[|: -]{3,})$/gm, "")
        .replace(/^[ \t]*(?:#{1,6}|>|[-+*])\s+/gm, "")
        .replace(/[*\x60~]|_{2,}/g, "")
        .replace(/\|/g, " ")
        .replace(/\n{2,}/g, "\n").trim();
}

module.exports = plugin.defineWindow((ctx) => {
    const audio = ctx.GetService("Audio");
    const toast = ctx.GetService("Toast");
    const prefs = ctx.GetService("Store").Value("preferences", { voice: "system", rate: "1" });
    const rev = ctx.CreateSignal();
    let playing = null;
    let voices = [{ label: "System default", value: "system" }];
    const rates = ["0.7", "0.8", "0.9", "1", "1.1", "1.2", "1.3", "1.5", "2"]
        .map(value => ({ value, label: value + "×" }));

    setTimeout(async () => {
        try {
            const installed = await audio.VoicesAsync();
            voices = voices.concat(installed.map(v => ({ value: v.id, label: v.name })));
            rev.Fire();
        } catch (_) { /* The system voice still works without enumeration. */ }
    }, 0);

    async function toggle(id, raw) {
        const previous = playing;
        if (previous) {
            playing = null;
            audio.StopSpeaking();
            rev.Fire();
            if (previous.id === id) return;
        }
        const text = prose(raw);
        if (!text) {
            toast.Info("No prose to read", "Code blocks and URLs are skipped.");
            return;
        }
        const run = { id };
        playing = run;
        rev.Fire();
        const options = prefs.Get();
        const speech = { rate: Number(options.rate) };
        if (options.voice !== "system") speech.voice = options.voice;
        try {
            // Each native speech request accepts at most 32 KiB. Prefer sentence boundaries.
            let rest = text;
            while (rest && playing === run) {
                let end = rest.length;
                if (end > 7000) {
                    const prefix = rest.slice(0, 7000);
                    end = Math.max(prefix.lastIndexOf(". "), prefix.lastIndexOf("\n")) + 1;
                    if (end < 3500) end = prefix.lastIndexOf(" ");
                    if (end < 1) end = 7000;
                }
                const ok = await audio.SpeakAsync(rest.slice(0, end), speech);
                if (!ok && playing === run) throw new Error("Speech unavailable");
                rest = rest.slice(end).trim();
            }
        } catch (_) {
            if (playing === run) toast.Error("Could not read aloud", "Try the system default voice in Settings → Read aloud.");
        } finally {
            if (playing === run) {
                playing = null;
                rev.Fire();
            }
        }
    }

    ctx.AddSlot({
        id: "listen",
        at: "session.message.footer",
        render: (view, props) => {
            if (!props.text) return null;
            const id = props.sessionId + "/" + props.messageId;
            const active = playing !== null && playing.id === id;
            const label = active ? "Stop reading" : "Read aloud";
            return view.Memo("listen", rev.Version(), () => ui.iconButton({
                key: "listen-" + id, icon: active ? "speaking" : "speaker",
                size: "small", w: 20, h: 20, variant: "ghost-muted", label, help: label, helpSide: "top",
                onPress: async () => { await toggle(id, props.text); },
            }));
        },
    });

    function choose(field, label, items) {
        return ui.select({
            key: "reader-" + field, label, options: items, value: prefs.Get()[field], shrink: true,
            onChange: e => {
                const next = { ...prefs.Get() };
                next[field] = e.value;
                prefs.Set(next);
                rev.Fire();
            },
        });
    }
    ctx.AddSettingsPage({
        id: "read-aloud", title: "Read aloud", icon: "speaker",
        description: "Listen to replies locally with a system voice. Code blocks and web addresses are skipped.",
        entries: [{ id: "reader-voice", title: "Voice", keywords: "speech audio" },
                  { id: "reader-rate", title: "Playback speed", keywords: "speech rate" }],
        render: v => v.Memo("reader-settings", rev.Version() + "/" + prefs.Version(), () =>
            ui.settingsList({key: "reader-settings"}, [
                ui.settingsRow({id: "reader-voice", title: "Voice"}, choose("voice", "Voice", voices)),
                ui.settingsRow({id: "reader-rate", title: "Playback speed"}, choose("rate", "Playback speed", rates)),
                ui.settingsRow({id: "reader-preview", title: "Voice preview"}, ui.button({
                    key: "preview", variant: "neutral", text: playing ? "Stop" : "Play sample",
                    onPress: async () => { await toggle(playing ? playing.id : "preview", "This is how your replies will sound."); },
                })),
            ])),
    });
});
