/**
 * External scheduler for Parvesz/Cloudflare-Gateway-Ops.
 *
 * GitHub's workflow_dispatch endpoint is used instead of GitHub's schedule
 * event. The GitHub token is provided only as a Cloudflare Worker secret.
 */
const OWNER = "Parvesz";
const REPOSITORY = "Cloudflare-Gateway-Ops";
const WORKFLOW_FILE = "gateway-maintenance.yml";
const GITHUB_API_VERSION = "2026-03-10";

const UPDATE_CRON = "17 */3 * * *";
const WEEKLY_CRON = "30 8 * * MON";

function jsonResponse(body, status = 200) {
  return new Response(JSON.stringify(body, null, 2), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store",
      "x-content-type-options": "nosniff",
    },
  });
}

async function dispatchTask(task, env) {
  if (!env.GITHUB_TOKEN) {
    throw new Error(
      "GITHUB_TOKEN is not configured. Add it as a Worker secret before scheduled dispatches can succeed."
    );
  }

  const endpoint =
    `https://api.github.com/repos/${OWNER}/${REPOSITORY}/actions/workflows/${WORKFLOW_FILE}/dispatches`;

  const response = await fetch(endpoint, {
    method: "POST",
    headers: {
      "accept": "application/vnd.github+json",
      "authorization": `Bearer ${env.GITHUB_TOKEN}`,
      "content-type": "application/json",
      "user-agent": "cloudflare-gateway-ops-scheduler",
      "x-github-api-version": GITHUB_API_VERSION,
    },
    body: JSON.stringify({
      ref: "main",
      inputs: {
        task,
        probe_count: "0",
      },
    }),
  });

  if (!response.ok) {
    // Do not log request headers or secret values.
    const detail = (await response.text()).slice(0, 500);
    throw new Error(
      `GitHub dispatch for task "${task}" failed with HTTP ${response.status}: ${detail}`
    );
  }

  console.log(
    JSON.stringify({
      event: "github_workflow_dispatched",
      owner: OWNER,
      repository: REPOSITORY,
      workflow: WORKFLOW_FILE,
      task,
      status: response.status,
      request_id: response.headers.get("x-github-request-id"),
      scheduled_at: new Date().toISOString(),
    })
  );
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (request.method === "GET" && url.pathname === "/health") {
      return jsonResponse({
        status: "ok",
        github_token_configured: Boolean(env.GITHUB_TOKEN),
        schedules: [
          { cron: UPDATE_CRON, tasks: ["update"] },
          { cron: WEEKLY_CRON, tasks: ["audit", "inventory"] },
        ],
      });
    }

    return new Response("Not found", { status: 404 });
  },

  async scheduled(controller, env) {
    let tasks;

    if (controller.cron === UPDATE_CRON) {
      tasks = ["update"];
    } else if (controller.cron === WEEKLY_CRON) {
      tasks = ["audit", "inventory"];
    } else {
      throw new Error(`Unexpected Cron Trigger: ${controller.cron}`);
    }

    // Dispatch sequentially so that each API result is checked before the
    // next weekly read-only task is submitted.
    for (const task of tasks) {
      await dispatchTask(task, env);
    }
  },
};
