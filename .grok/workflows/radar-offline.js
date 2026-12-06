/**
 * ---
 * name: radar-offline
 * description: Read the public grok-radar vault and the frozen W01 share. Do not post, pay, or call the network.
 * when_to_use: When summarizing reviewed facts without spending API credits
 * phase: Read -- Read schema/share/example-w01.json and the public vault
 * phase: Report -- Merge the notes into one short status
 * ---
 */

export default async function radarOffline(args) {
  const topic = args?.query ?? "northglass-lanterns";
  const notes = await host
    .agent(
      "Read schema/share/example-w01.json and public vault observations. " +
        "Report reviewed facts for " +
        topic +
        ". Do not post, pay, create accounts, or use the network. " +
        "Never pass --always-approve.",
      { label: "Read/vault", readonly: true },
    )
    .wait();
  if (notes.status !== "completed") {
    return "Vault read did not finish.";
  }
  return notes.text;
}
