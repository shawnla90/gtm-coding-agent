# Lead Scorer MCP

Lead Scorer connects a coding agent to the workspace where a founder or GTM team
tracks market conversations, prepares content and outreach, and follows sales
opportunities. A weekly review can bring the editorial calendar and commercial
follow-ups into one conversation.

- **Category** · CRM, content, and sales follow-up
- **Connection** · Hosted Streamable HTTP MCP with OAuth 2.1
- **Cost** · The free plan includes the core CRM and standard MCP access. Some
  enrichment and scoring operations use credits. [Official pricing](https://lead-scorer.com/#pricing)
- **Setup** · [MCP guide](https://lead-scorer.com/docs/mcp) and
  [Lead Scorer Outreach plugin](https://lead-scorer.com/plugin)

## Connect in Claude Code

```bash
claude mcp add --transport http lead-scorer https://mcp.lead-scorer.com/mcp
```

Open `/mcp`, select Lead Scorer, and complete sign-in and consent in the browser.
Use the workspace you intend to review. The plugin also packages 32 skills,
including editorial planning, lead qualification, and outreach review.

## Start with a weekly review

1. Read the next seven days of LinkedIn content with `get_content_calendar`.
2. Read upcoming meetings and follow-ups with `get_agenda`.
3. If you need prospect context, discover the relevant list with
   `get_lead_lists`. Keep the report grounded in the saved workspace.

```text
Review the next seven days in my Lead Scorer workspace, using my workspace
timezone. Show scheduled content, sales follow-ups and meetings, and gaps
that need my review. Read existing data only. Keep the report in this chat.
```

An empty calendar or agenda can be a valid result. If the account needs to
reconnect or a feature is unavailable, name that gap before drawing a conclusion.

## Review before changing the workspace

Content Studio and engagement watches depend on account availability.
Scheduling approved LinkedIn content requires a connected LinkedIn account and
approval of the post and time. Review outreach drafts before they go out.
Keep tokens, contact data, and campaign exports out of this repository.
