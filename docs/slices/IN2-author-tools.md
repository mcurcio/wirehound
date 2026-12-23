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
| `profile_set` | `PUT /v1/profile`, when the draft makes no gated change | the profile |
| `profile_set_gated` | `PUT /v1/profile`, when it makes exactly the gated changes named | the profile |
| `feedback_record` | `POST /v1/feedback` | adds feedback |
| `feedback_list` | `GET /v1/feedback?since=` | nothing |

**Gating (D3).** A write whose draft makes a gated change goes only through `profile_set_gated`, which takes the changes
`profile_preview` answered as an argument and is refused unless they are the changes the call makes; `profile_set`
refuses such a draft, and `profile_set_gated` refuses one with none. A tool gate in the install asks a person before
every `profile_set_gated` call and needs no rule on its arguments (the first cut had one `profile_set` whose
empty `changes` a gate was to match, which the install's gate cannot express). wirehound holds no approval of its
own.

**Callers.** `/mcp` (streamable HTTP, stateless, JSON answers) takes `Authorization: Bearer <token>`, one token per
install, held by its MCP gateway. The service never decides who a person is.

**Outside text.** Every story field is a checked line or a publisher's caption typed as theirs; the tools label the
publisher's fields as outside content in their descriptions. No tool returns raw article text.

## Green when

| # | Criterion |
|---|---|
| 1 | `profile_set` with a gated change, and `profile_set_gated` with a `changes` argument that differs from what the call makes, are refused, and store nothing |
| 2 | Each tool's result validates against the published models |
| 3 | The service holds no state and no secret but its two logins and the bearer token its callers present |
