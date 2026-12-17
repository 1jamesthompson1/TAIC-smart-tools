# api

Typed browser API helpers for the TAIC SPA.

All requests include the session cookie and, once a session has loaded, the
`X-CSRF-Token` header required by mutating backend routes.

## Classes

### ApiError

Error returned by the API wrapper, preserving the HTTP status code.

#### Extends

- `Error`

#### Constructors

##### Constructor

```ts
new ApiError(status, message): ApiError;
```

###### Parameters

| Parameter | Type |
| ------ | ------ |
| `status` | `number` |
| `message` | `string` |

###### Returns

[`ApiError`](#apierror)

###### Overrides

`Error.constructor`

#### Properties

| Property | Type |
| ------ | ------ |
| <a id="status"></a> `status` | `number` |

## Functions

### apiFetch()

```ts
function apiFetch<T>(path, options?): Promise<T>;
```

Call an admin API route under `/api/admin`.

#### Type Parameters

| Type Parameter |
| ------ |
| <a id="type-parameter-t"></a> `T` |

#### Parameters

| Parameter | Type |
| ------ | ------ |
| `path` | `string` |
| `options?` | `RequestInit` |

#### Returns

`Promise`\<`T`\>

***

### appFetch()

```ts
function appFetch<T>(path, options?): Promise<T>;
```

Call a user-facing API route under `/api`.

#### Type Parameters

| Type Parameter |
| ------ |
| <a id="type-parameter-t-1"></a> `T` |

#### Parameters

| Parameter | Type |
| ------ | ------ |
| `path` | `string` |
| `options?` | `RequestInit` |

#### Returns

`Promise`\<`T`\>

***

### conversationPath()

```ts
function conversationPath(username, id): string;
```

Build the admin conversation path for a username and conversation ID.

#### Parameters

| Parameter | Type |
| ------ | ------ |
| `username` | `string` |
| `id` | `string` |

#### Returns

`string`

***

### getCsrfToken()

```ts
function getCsrfToken(): string;
```

Return the CSRF token currently held by this module.

#### Returns

`string`

***

### loadAppSession()

```ts
function loadAppSession(): Promise<AppSession>;
```

Load the current session and cache its CSRF token.

#### Returns

`Promise`\<[`AppSession`](../types/index.md#appsession)\>

***

### rawConversationUrl()

```ts
function rawConversationUrl(username, id): string;
```

Build the raw-JSON download URL for a conversation.

#### Parameters

| Parameter | Type |
| ------ | ------ |
| `username` | `string` |
| `id` | `string` |

#### Returns

`string`

***

### redirectToLogin()

```ts
function redirectToLogin(): void;
```

Redirect the browser to App Service Easy Auth sign-in.

#### Returns

`void`

***

### setCsrfToken()

```ts
function setCsrfToken(token): void;
```

Store the CSRF token returned by `/api/session` for later requests.

#### Parameters

| Parameter | Type |
| ------ | ------ |
| `token` | `string` |

#### Returns

`void`
