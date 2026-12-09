# components/Spinner

Loading indicators and skeleton placeholders used across the SPA.

## Functions

### Loading()

```ts
function Loading(__namedParameters): Element;
```

Render a centred loading block with a message.

#### Parameters

| Parameter | Type |
| ------ | ------ |
| `__namedParameters` | \{ `label?`: `string`; \} |
| `__namedParameters.label?` | `string` |

#### Returns

`Element`

***

### SkeletonList()

```ts
function SkeletonList(__namedParameters): Element;
```

Render skeleton list items while a sidebar or list loads.

#### Parameters

| Parameter | Type |
| ------ | ------ |
| `__namedParameters` | \{ `rows?`: `number`; \} |
| `__namedParameters.rows?` | `number` |

#### Returns

`Element`

***

### SkeletonRows()

```ts
function SkeletonRows(__namedParameters): Element;
```

Render skeleton rows for a table or grid while data loads.

#### Parameters

| Parameter | Type |
| ------ | ------ |
| `__namedParameters` | \{ `columns?`: `number`; `rows?`: `number`; \} |
| `__namedParameters.columns?` | `number` |
| `__namedParameters.rows?` | `number` |

#### Returns

`Element`

***

### Spinner()

```ts
function Spinner(__namedParameters): Element;
```

Render a spinning loader with an optional accessible label.

#### Parameters

| Parameter | Type |
| ------ | ------ |
| `__namedParameters` | \{ `label?`: `string`; `size?`: `number`; \} |
| `__namedParameters.label?` | `string` |
| `__namedParameters.size?` | `number` |

#### Returns

`Element`

***

### TypingIndicator()

```ts
function TypingIndicator(__namedParameters): Element;
```

Render animated dots indicating that the assistant is working.

#### Parameters

| Parameter | Type |
| ------ | ------ |
| `__namedParameters` | \{ `label?`: `string`; \} |
| `__namedParameters.label?` | `string` |

#### Returns

`Element`
