// pi extension: ask the user before each bash, edit or write tool call.
// usage: pi -e pi-approve-gate.ts
// pi has no approval dialogs. This extension shows a confirm dialog in the TUI
// (hc reports the status "blocked"). Without a UI (pi -p) it blocks these tools.
export default function (pi: any) {
  pi.on("tool_call", async (event: any, ctx: any) => {
    if (!["bash", "edit", "write"].includes(event.toolName)) return undefined;
    if (!ctx.hasUI) return { block: true, reason: "No UI to approve " + event.toolName };
    const detail = event.toolName === "bash" ? String(event.input.command) : String(event.input.path);
    const ok = await ctx.ui.confirm("Allow " + event.toolName + "?", detail);
    return ok ? undefined : { block: true, reason: "Blocked by user" };
  });
}
