import { useQuery } from '@tanstack/react-query'
import { read, useSession, workspaceKey, type Schema } from '../api'
import type { Job } from './presentation'

export function useJobs() {
  const { actor, api, path } = useSession()
  return useQuery({ queryKey: workspaceKey(actor,'business-jobs'), refetchInterval: 20_000, queryFn: async () => {
    const jobs: Job[] = []
    let offset: number | null = 0
    while (offset !== null) {
      const page: Schema['Page_WorkspaceJob_'] = await read(api.GET('/agencies/{agency_slug}/job-workspace',
        { params: { path, query: { limit:50, offset } } }))
      jobs.push(...page.records)
      offset = page.next_offset
    }
    return jobs
  } })
}
