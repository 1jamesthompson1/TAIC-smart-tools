# components/ActivityStepCard

## Interfaces

### ActivityStepView

Normalised view of one reasoning or tool-call step.

Both the live assistant thread (assistant-ui parts) and the admin transcript
(stored activity steps) map their own data into this shape.

#### Properties

| Property | Type |
| ------ | ------ |
| <a id="arguments"></a> `arguments?` | `string` |
| <a id="callid"></a> `callId?` | `string` |
| <a id="content"></a> `content?` | `string` |
| <a id="kind"></a> `kind` | `"reasoning"` \| `"tool"` |
| <a id="output"></a> `output?` | `string` |
| <a id="running"></a> `running?` | `boolean` |
| <a id="title"></a> `title` | `string` |

## Functions

### ActivityStepCard()

```ts
function ActivityStepCard(__namedParameters): Element;
```

Collapsible card shared by the chat and admin transcript views.

#### Parameters

| Parameter | Type |
| ------ | ------ |
| `__namedParameters` | \{ `step`: [`ActivityStepView`](#activitystepview); \} |
| `__namedParameters.step` | [`ActivityStepView`](#activitystepview) |

#### Returns

`Element`

***

### ToolOutput()

```ts
function ToolOutput(__namedParameters): Element;
```

Render tool output, converting embedded HTML tables into safe React tables.

Everything outside a table stays in a `<pre>` block. Tables are rebuilt from
parsed text rather than injected as HTML.

#### Parameters

| Parameter | Type |
| ------ | ------ |
| `__namedParameters` | \{ `text`: `string`; \} |
| `__namedParameters.text` | `string` |

#### Returns

`Element`
