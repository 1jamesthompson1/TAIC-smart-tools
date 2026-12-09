# App

Application shell: loads the session, configures the router, and guards
admin routes. Server-side authorization remains authoritative.

## Functions

### App()

```ts
function App(): Element;
```

Root SPA component that renders the session-aware route table.

#### Returns

`Element`
