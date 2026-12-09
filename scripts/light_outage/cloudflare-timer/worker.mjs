const endpoint = "https://api.github.com/repos/dlevchuk/homelab/actions/workflows/power.yml/dispatches";

export default {
  async scheduled(controller, env) {
    if (!env.GITHUB_DISPATCH_TOKEN) {
      throw new Error("Missing GitHub dispatch secret");
    }

    // Do not retry automatically: a timed-out request might already have queued a run.
    const response = await fetch(endpoint, {
      method: "POST",
      redirect: "error",
      signal: AbortSignal.timeout(15_000),
      headers: {
        Accept: "application/vnd.github+json",
        Authorization: `Bearer ${env.GITHUB_DISPATCH_TOKEN}`,
        "Content-Type": "application/json",
        "User-Agent": "homelab-power-alerts-timer",
        "X-GitHub-Api-Version": "2022-11-28",
      },
      body: JSON.stringify({ ref: "main", inputs: { cloudflare_timer: true } }),
    });
    if (response.body) await response.body.cancel();
    if (!response.ok) throw new Error(`GitHub rejected dispatch (HTTP ${response.status})`);

    // Acceptance is not delivery; only the GitHub job reports to Healthchecks.
    console.info("GitHub dispatch accepted", { scheduledAt: new Date(controller.scheduledTime).toISOString() });
  },
};
