/**
 * The forms client's bearer token: the signed-in session's (see `src/auth`),
 * or `VITE_API_TOKEN` in development when nobody is signed in.
 */
export { getAccessToken as getToken } from "../auth/api";
