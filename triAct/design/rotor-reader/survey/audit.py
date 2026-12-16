"""Dimensionally check the production fixture's real photosites and planning assumptions."""
from pathlib import Path
import sys,hashlib,json,itertools,math
import numpy as np
import cv2
P=Path(__file__).resolve().parent
sys.path.insert(0,str(P));sys.path.insert(0,str(P.parents[3]))
from geometry import CameraMode,fit_affine,overlap,required_native_crop
from triAct.console.test_metric_fields import MetricInspectionSlide
from triAct.console.test_stage_metrology import SCALE
from triAct.stage_datum.fixture import profile
from triAct.design.rotary_geometry import MOTOR_STEPS_PER_SPINDLE_TURN
from simlab.world import SceneParams
from simlab import imaging

def main():
    s=MetricInspectionSlide(None)
    mode=CameraMode((2048,1536),3.2,(512,256,1024,1024),2,10,.32);m=mode.dimensions()
    assert math.isclose(s.pitch_mm,m['specimen_um_per_output_pixel']/1000) and [s.size,s.size]==m['output_px']
    poses=[[0,0],[SCALE[0],0],[0,SCALE[1]],[SCALE[0],SCALE[1]],[.028,-.020],[-.034,-.016],[.018,.042],[0,0]]
    observed=[];hashes=[]
    for i,pos in enumerate(poses):
        payload=s.frame(140+i,pos,40).tobytes();assert len(payload)==s.size**2*2
        hashes.append(hashlib.sha256(payload).hexdigest())
        raw=np.frombuffer(payload,dtype='<u2').reshape((s.size,s.size)).astype(np.float32)
        # Averaging a Bayer 2x2 cell avoids registering the stationary CFA lattice.
        plane=raw.reshape(s.size//2,2,s.size//2,2).mean(axis=(1,3))
        if i==0:
            base=plane.copy();observed.append([0.,0.]);continue
        window=cv2.createHanningWindow((plane.shape[1],plane.shape[0]),cv2.CV_32F)
        shift,response=cv2.phaseCorrelate(base.copy(),plane.copy(),window)
        assert response>.45,(i,response)
        observed.append((2*np.array(shift)).tolist())
    measured=np.linalg.lstsq(np.array(poses)[1:4],np.array(observed)[1:4],rcond=None)[0].T
    # A maximum 2% slope deviation allows the subpixel correlation estimator (roughly half an output pixel on a 25-pixel movement).
    predicted=np.array(poses[4:])@measured.T
    errors=np.linalg.norm(predicted-np.array(observed[4:]),axis=1)
    assert np.linalg.det(measured)<0 and np.max(np.abs(measured-np.diag([500.,-500.])))<10 and errors.max()<.9,(measured,errors)
    # These affine-test correspondences are algebra fixtures. The camera-shift
    # experiment above uses real native rendered photosites as its measurement.
    C=np.array([[475.,-95],[95,475]]);A=np.array([[-500.,25],[11.,505.]])
    grid=np.array(list(itertools.product((-.23,0,.23),(-.21,.21))))
    def obs(ps):
        return [[*g,*p,*(C@g+A@p+[256.,250.])] for g in grid for p in ps]
    reg=fit_affine(obs([[0.,0.],[.09,0.],[0.,.07]]),obs([[-.085,0.],[0.,-.065],[-.04,.04]]))
    assert np.allclose(reg['stage_px_per_mm'],A) and reg['holdout_max_error_px']<1e-8
    try:fit_affine(obs([[0,0],[.05,0]]),obs([[-.01,.01],[-.07,.02]]))
    except ValueError:pass
    else:raise AssertionError('one-axis fit admitted')
    crop=required_native_crop([1.024,1.024],3.2,10,.5);assert crop[1]>1536
    U=profile()['radial_bound_mm'];ideal=np.diag([500.,-500.]);zero=np.zeros(2)
    def case(first,second,u,fiterr=0.):
        return overlap([512,512],ideal,first,second,[u,u],registration_residual_px=[fiterr]*2,matrix_row_error_px_per_mm=[0,0])
    pairs=[]
    for a,b in itertools.combinations(s.stops,2):
        o=case(a,b,U);pairs.append({'centers_mm':[a,b],**o});assert not o['guaranteed_area_fraction'] and not case(a,b,0)['guaranteed_area_fraction']
    assert case([0,0],[.25,0],.2)['guaranteed_area_fraction']>.22 and case([0,0],[.5,0],.35)['guaranteed_area_fraction']==0
    compare={}
    for mag in (4,10,40):
        compare[str(mag)]={str(relay):CameraMode((2048,1536),3.2,(0,0,2048,1536),1,mag,relay).dimensions() for relay in (.5,1.0)}
    data={'stock_sensor':'UCMOS03100KPA/TP603100A, ToupTek catalog; KPB has a different sensor','test_source_sha256':hashlib.sha256(Path(sys.modules[MetricInspectionSlide.__module__].__file__).read_bytes()).hexdigest(),'fixture_mode':m,'fixture_crop_unbinned_xywh':mode.crop_xywh,'conditional_stock_full_fields_mm':compare,'infeasible_10x_half_relay_native_size_for_square':crop,'native_fixture_carriage_mm_per_downstream_pulse':SCALE,'generic_simlab_um_per_pulse':SceneParams().stage_um_per_rev/MOTOR_STEPS_PER_SPINDLE_TURN,'generic_simlab_field_um_at_4_10_40':{str(k):imaging.FRAME_PX*10/k for k in (4,10,40)},'independent_rendered_motion':{'phase_method':'2x2 CFA cell average phase correlation, convert back to native 512² output coordinates','true_xy_mm':poses,'measured_xy_shift_px':observed,'sha256_of_fixture_raw_u16':hashes,'measured_stage_px_per_mm':measured.tolist(),'held_out_and_return_max_error_px':float(errors.max())},'dimensional_affine_test':reg,'declared_stage_fixture_radial_error_mm':U,'actual_three_selected_fields':pairs,'example_adjacent_0_25mm_observed_centers':case([0,0],[.25,0],U),'example_0_50mm_centers_waypoint_only':case([0,0],[.5,0],.35),'scope':'Dimensioned dry optical fixture and analytical coverage lower bounds. No commissioning, sensor qualification, physical motion or clinical interpretation.'}
    (P/'evidence.json').write_text(json.dumps(data,indent=2)+'\n')
if __name__=='__main__':main()
