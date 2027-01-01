/**
 * The dependency picker of one project's page. It names the projects already
 * linked with one read by id, and reads the ones to choose from only once it
 * is opened: the first page of the workspace's projects, and whatever the
 * typed text finds through the server. The page itself never waits on a read
 * of every project.
 */

import type React from 'react';
import { useMemo, useState } from 'react';
import { usePagedWorkspaceProjects } from '../../hooks/useWorkspaceProjects';
import {
  useProjectMatches,
  useProjectsById,
  withProjects,
} from '../../hooks/useProjectLookup';
import type { ProjectRelationType } from '../../types/Api';
import { DependencyPicker } from './ProjectPickers';

/** Props for ProjectDependencyPicker: the project, the side and its links. */
export interface ProjectDependencyPickerProps {
  workspaceId: string;
  /** The project whose dependencies these are, never offered itself. */
  projectId: string;
  /** `blocked_by` for the projects this one waits on, `blocks` for the ones it holds up. */
  type: ProjectRelationType;
  /** The linked project ids on this side. */
  value: string[];
  /** The project ids linked the other way, offered disabled. */
  opposite: string[];
  disabled?: boolean;
  /** Links the picked project, or unlinks it when it is already linked. */
  onToggle: (projectId: string) => void;
}

/** Picks one side of a project's dependencies, reading the choices on open. */
export const ProjectDependencyPicker: React.FC<
  ProjectDependencyPickerProps
> = ({
  workspaceId,
  projectId,
  type,
  value,
  opposite,
  disabled = false,
  onToggle,
}) => {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const {
    projects: firstPage,
    error,
    isLoading,
  } = usePagedWorkspaceProjects(workspaceId, '', open);
  const { projects: found, isSearching } = useProjectMatches(
    workspaceId,
    query,
    open
  );
  const linked = useProjectsById(workspaceId, value, firstPage);
  const candidates = useMemo(
    () =>
      withProjects(withProjects(firstPage, linked), found).filter(
        (project) => project.project_id !== projectId
      ),
    [firstPage, linked, found, projectId]
  );
  const emptyMessage =
    isLoading || isSearching
      ? 'Loading projects'
      : error !== null && candidates.length === 0
        ? 'Could not load projects'
        : 'No results';

  return (
    <DependencyPicker
      type={type}
      value={value}
      opposite={opposite}
      candidates={candidates}
      disabled={disabled}
      emptyMessage={emptyMessage}
      onToggle={onToggle}
      onQueryChange={setQuery}
      onOpenChange={(next) => {
        setOpen(next);
        if (!next) setQuery('');
      }}
    />
  );
};

export default ProjectDependencyPicker;
