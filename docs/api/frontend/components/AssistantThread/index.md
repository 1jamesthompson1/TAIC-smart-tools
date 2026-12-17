# components/AssistantThread

Assistant chat thread built on assistant-ui primitives.

Renders Markdown messages, grouped reasoning/tool activity, the composer,
steering controls, and queued messages.

## Functions

### AssistantThread()

```ts
function AssistantThread(__namedParameters): Element;
```

Render the assistant thread, empty-state suggestions, and composer.

#### Parameters

| Parameter | Type |
| ------ | ------ |
| `__namedParameters` | \{ `suggestions`: `string`[]; `welcomeMessage`: `string`; \} |
| `__namedParameters.suggestions` | `string`[] |
| `__namedParameters.welcomeMessage` | `string` |

#### Returns

`Element`
