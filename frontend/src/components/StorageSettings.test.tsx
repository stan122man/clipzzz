import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { StorageSettings } from './StorageSettings';
import { api } from '../api';
const status={limit_gb:40,used_bytes:80e9,protected_bytes:20e9,reclaimable_bytes:60e9,over_budget:true,message:'safe'};
afterEach(()=>vi.restoreAllMocks());
it('shows protected files, saves budget and reports a safe cleanup',async()=>{
 vi.spyOn(api,'playbackStorage').mockResolvedValue(status);
 const set=vi.spyOn(api,'setPlaybackStorageLimit').mockResolvedValue({...status,limit_gb:80});
 const clean=vi.spyOn(api,'cleanPlaybackStorage').mockResolvedValue({...status,freed_bytes:30e9});
 render(<StorageSettings/>);await screen.findByText('80.0 GB');
 expect(screen.getByText(/Full episodes, exports/)).toBeInTheDocument();
 fireEvent.change(screen.getByLabelText('Playback cache target'),{target:{value:'80'}});
 await waitFor(()=>expect(set).toHaveBeenCalledWith(80));await screen.findByText(/Cache target saved/);
 fireEvent.click(screen.getByText('Clean old playback files to target'));
 await screen.findByText('Freed 30.0 GB. Protected files were kept.');expect(clean).toHaveBeenCalledTimes(1);
});
it('does not pretend a deferred cleanup freed space',async()=>{
 vi.spyOn(api,'playbackStorage').mockResolvedValue(status);
 vi.spyOn(api,'cleanPlaybackStorage').mockResolvedValue({...status,deferred:true,freed_bytes:0});
 render(<StorageSettings/>);await screen.findByText('80.0 GB');fireEvent.click(screen.getByText('Clean old playback files to target'));
 await screen.findByText(/Cleanup deferred while work is running/);
});
