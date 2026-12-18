"""Every guarded route resolves a caller from the staging gate's claim shape.

Staging's access gate is a REQUEST authorizer, so it publishes its claims JSON
encoded under one `authorizer.lambda` key rather than as the native
`authorizer.jwt.claims` map. Authorization that read only the native shape answered
401 to every signed in caller on every non-identity route, and every unit test
stayed green because they all signed in through the native shape.

One route asserting this is not enough: the failure was a claims reader, and a
reader is reached by every route alike, so the regression hides anywhere a single
example does not look. This package drives the whole contract instead, split by
domain so no one module carries the whole route table. The bar is only that the
route does not answer 401: a 404 on a seeded workspace the caller is not in, a 422
on a body these tests do not build and a 405 are all the route having resolved its
caller and then decided something else.
"""
