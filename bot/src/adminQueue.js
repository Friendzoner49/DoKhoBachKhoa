// The one queue of commands the owner confirmed in the bot, waiting for the desktop app (which
// owns the ledger and the catalog) to apply them. Entries: { id, type: "pay" | "reopen", ... }.
export const CMDS_KEY = "adm:paycmds";

export async function listCommands(env) {
  const raw = await env.ORDER_KV.get(CMDS_KEY);
  return raw ? JSON.parse(raw) : [];
}

// false = a command with that id is already waiting (a double tap queues one only).
export async function queueCommand(env, cmd) {
  const queue = await listCommands(env);
  if (queue.some((c) => c.id === cmd.id)) return false;
  queue.push(cmd);
  await env.ORDER_KV.put(CMDS_KEY, JSON.stringify(queue));
  return true;
}

export async function removeCommands(env, ids) {
  const rest = (await listCommands(env)).filter((c) => !ids.has(c.id));
  await env.ORDER_KV.put(CMDS_KEY, JSON.stringify(rest));
}
