# format

Shared number, money, and text formatting helpers for the SPA.

## Functions

### decimal()

```ts
function decimal(value, digits?): string;
```

Format a number with a fixed number of decimal places.

#### Parameters

| Parameter | Type | Default value |
| ------ | ------ | ------ |
| `value` | `number` \| `null` \| `undefined` | `undefined` |
| `digits?` | `number` | `1` |

#### Returns

`string`

***

### money()

```ts
function money(value, symbol?): string;
```

Format a USD amount, using an em dash for missing values and a less-than
marker for very small non-zero amounts.

#### Parameters

| Parameter | Type | Default value |
| ------ | ------ | ------ |
| `value` | `number` \| `null` \| `undefined` | `undefined` |
| `symbol?` | `string` | `"$"` |

#### Returns

`string`

***

### moneyNZD()

```ts
function moneyNZD(value, nzdPerUsd): string;
```

Convert a USD amount to NZD using the supplied rate and format it.

#### Parameters

| Parameter | Type |
| ------ | ------ |
| `value` | `number` \| `null` \| `undefined` |
| `nzdPerUsd` | `number` \| `null` \| `undefined` |

#### Returns

`string`

***

### number()

```ts
function number(value): string;
```

Format a number with locale separators, or an em dash when missing.

#### Parameters

| Parameter | Type |
| ------ | ------ |
| `value` | `number` \| `null` \| `undefined` |

#### Returns

`string`

***

### text()

```ts
function text(value): string;
```

Return text unchanged, or an em dash for null/undefined/empty values.

#### Parameters

| Parameter | Type |
| ------ | ------ |
| `value` | `string` \| `null` \| `undefined` |

#### Returns

`string`
