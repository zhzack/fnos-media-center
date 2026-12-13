import { albumApi } from './albumApi';
import { apiRequest, resolveMediaHubUrl, setMediaHubBase } from './http';
import { hubApi } from './hubApi';
import { libraryApi } from './libraryApi';
import { movieApi } from './movieApi';
import { systemApi } from './systemApi';

export { albumApi, apiRequest, hubApi, libraryApi, movieApi, resolveMediaHubUrl, setMediaHubBase, systemApi };

/** Compatibility facade aggregating all domain API clients. */
export const api = {
  ...albumApi,
  ...movieApi,
  ...hubApi,
  ...libraryApi,
  ...systemApi,
};
