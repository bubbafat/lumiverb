import { useNavigate } from "react-router-dom";
import { DirectoryTree } from "./DirectoryTree";
import { DrawerOverlay } from "./DrawerOverlay";

interface FolderDrawerProps {
  libraryId: string;
  /** The one the page is narrowed to. */
  folder?: string;
  open: boolean;
  onClose: () => void;
  onFolder: (path: string | null) => void;
  /** Excluding and archiving a folder are the library's editors'. */
  canEdit: boolean;
  onArchive: (libraryId: string, path: string, count: number) => void;
}

/** A library's folders on a phone, slid in from the side (on a wider screen the sidebar has them). */
export function FolderDrawer({ libraryId, folder, open, onClose, onFolder, canEdit, onArchive }: FolderDrawerProps) {
  const navigate = useNavigate();
  return (
    <DrawerOverlay open={open} onClose={onClose}>
      <div className="p-3">
        <DirectoryTree
          libraryId={libraryId}
          activePath={folder ?? null}
          onNavigate={(path) => {
            onFolder(path);
            onClose();
          }}
          onExcludeFolder={canEdit ? (path) => {
            onClose();
            navigate(`/libraries/${libraryId}/settings?tab=filters&exclude=${encodeURIComponent(path + "/**")}`);
          } : undefined}
          onArchiveFolder={canEdit ? (path, count) => {
            onClose();
            onArchive(libraryId, path, count);
          } : undefined}
        />
      </div>
    </DrawerOverlay>
  );
}
