# IN2 · Tools for the profile's author

**Delivers:** an MCP face over the Interest desk's author API and Consumer API's stories, so an agent can read
stories with their verdicts, keep the profile and record what its reader said. Release 2.6.0.

**After:** IN1. **Packages:** a new `author_tools` service (MCP over streamable HTTP), docs.

## The tools

| Tool | Calls | Changes |
|---|---|---|
| `stories_list` | `GET /v1/stories` (`since` or `after`, `kept`) | nothing |
| `story_get` | `GET /v1/stories/{id}` (new in Consumer API, scope `deliver`): one story as a page reports it | nothing |
| `profile_get` | `GET /v1/profile` | nothing |
| `profile_preview` | `PUT /v1/profile?dry-run=true` | nothing; answers the gated changes it would make |
| `profile_set` | `PUT /v1/profile` | the profile |
| `feedback_record` | `POST /v1/feedback` | adds feedback |
| `feedback_list` | `GET /v1/feedback?since=` | nothing |

**Gating (D3).** `profile_set` takes the changes `profile_preview` answered as an argument and is refused unless they
are the changes the call makes. A tool gate in the install matches that argument: a call whose changes are empty can run
without a person, any other needs one. wirehound holds no approval of its own.

**Callers.** `/mcp` (streamable HTTP, stateless, JSON answers) takes `Authorization: Bearer <token>`, one token per
install, held by its MCP gateway. The service never decides who a person is.

**Outside text.** Every story field is a checked line or a publisher's caption typed as theirs; the tools label the
publisher's fields as outside content in their descriptions. No tool returns raw article text.

## Green when

| # | Criterion |
|---|---|
| 1 | `profile_set` with a `changes` argument that differs from what the call makes is refused, and stores nothing |
| 2 | Each tool's result validates against the published models |
| 3 | The service holds no state and no secret but its two logins and the bearer token its callers present |
