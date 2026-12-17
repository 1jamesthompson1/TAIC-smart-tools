# components/ConfirmDialog

Accessible confirmation dialog used before destructive actions.

## Functions

### ConfirmDialog()

```ts
function ConfirmDialog(__namedParameters): Element | null;
```

Render a modal confirmation prompt when `open` is true.

#### Parameters

| Parameter | Type |
| ------ | ------ |
| `__namedParameters` | \{ `confirmLabel?`: `string`; `danger?`: `boolean`; `message`: `string`; `onCancel`: () => `void`; `onConfirm`: () => `void`; `open`: `boolean`; `title`: `string`; \} |
| `__namedParameters.confirmLabel?` | `string` |
| `__namedParameters.danger?` | `boolean` |
| `__namedParameters.message` | `string` |
| `__namedParameters.onCancel` | () => `void` |
| `__namedParameters.onConfirm` | () => `void` |
| `__namedParameters.open` | `boolean` |
| `__namedParameters.title` | `string` |

#### Returns

`Element` \| `null`
