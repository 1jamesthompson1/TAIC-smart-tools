# fuzzy

Fuzzy matching used by the conversation sidebar.

## Functions

### fuzzyMatch()

```ts
function fuzzyMatch(text, query): boolean;
```

Match text loosely, tolerating prefixes and small spelling mistakes.

#### Parameters

| Parameter | Type |
| ------ | ------ |
| `text` | `string` |
| `query` | `string` |

#### Returns

`boolean`
