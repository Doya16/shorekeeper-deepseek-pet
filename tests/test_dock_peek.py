"""The tucked pose has its own art (贴边探头), and a drag or hover that the mouse does not hold ends by itself."""
import pathlib,tempfile,time,unittest
from unittest.mock import patch
from PySide6.QtCore import QEvent,QPoint,QPointF,Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication
from shorekeeper_pet import pet as module
from shorekeeper_pet.bindings import GESTURE_SECONDS,BindingMap,PlaybackController
from shorekeeper_pet.config_io import save_atomic


class PeekBindingTests(unittest.TestCase):
    def setUp(self):
        self.map=BindingMap({'a':{'idle':'one','hover':'two','drag':'one'}},['one','two','three'],set())

    def test_peek_follows_the_hover_art_until_it_gets_its_own(self):
        self.assertIn('peek',self.map.states)
        self.assertEqual(self.map.resolve('a','peek')['asset'],'two')
        self.map.set('hover',asset='three');self.assertEqual(self.map.resolve('a','peek')['asset'],'three')
        self.assertFalse(self.map.resolve('a','peek')['custom'])
        self.map.set('peek',asset='one');self.map.set('hover',asset='two')
        self.assertEqual(self.map.resolve('a','peek')['asset'],'one');self.assertTrue(self.map.resolve('a','peek')['custom'])
        self.map.reset('peek');self.assertEqual(self.map.resolve('a','peek')['asset'],'two')

    def test_a_saved_peek_choice_survives_a_reload_and_a_missing_one_falls_back(self):
        self.map.set('peek',asset='three')
        restored=BindingMap(self.map.defaults,['one','two','three'],set(),self.map.to_dict())
        self.assertEqual(restored.resolve('a','peek')['asset'],'three')
        gone=BindingMap(self.map.defaults,['one','two'],set(),{'peek':{'asset':'three'}})
        self.assertEqual(gone.resolve('a','peek')['asset'],'two')

    def test_without_hover_there_is_no_peek(self):
        self.assertNotIn('peek',BindingMap({'a':{'idle':'one'}},['one'],set()).states)


class GestureTimingTests(unittest.TestCase):
    def setUp(self):
        self.map=BindingMap({'a':{s:'gif' for s in ('idle','thinking','working','pet','drag','hover','drop')}},['gif'],{'pet','drop'})
        self.p=PlaybackController(lambda state:self.map.resolve('a',state),lambda aid:(1000,1800))

    def test_a_held_drag_or_hover_lasts_until_the_mouse_ends_it(self):
        for state in ('drag','hover'):
            self.p.enter(state,0,'interaction',held=True);self.p.tick(9999);self.assertEqual(self.p.state,state)

    def test_a_loose_drag_or_hover_ends_by_itself(self):
        for owner in ('interaction','chain','live'):
            for state in ('drag','hover'):
                self.p.enter(state,0,owner);self.p.tick(GESTURE_SECONDS-.01);self.assertEqual(self.p.state,state,(owner,state))
                self.p.tick(GESTURE_SECONDS);self.assertEqual(self.p.state,'idle',(owner,state))

    def test_a_loose_gesture_ignores_hold_and_its_own_loop_time_still_counts(self):
        self.map.set('drag',next_state='hold');self.p.enter('drag',0);self.p.tick(GESTURE_SECONDS);self.assertEqual(self.p.state,'idle')
        self.map.set('hover',loop_seconds=9);self.p.enter('hover',0);self.p.tick(8.9);self.assertEqual(self.p.state,'hover')
        self.p.tick(9);self.assertEqual(self.p.state,'idle')

    def test_a_chained_hover_ends_and_the_task_comes_back(self):
        self.map.set('pet',next_state='hover');self.p.set_live('working','turn',0);self.p.enter('pet',1)
        self.p.tick(4);self.assertEqual((self.p.state,self.p.owner),('hover','chain'))
        self.p.tick(4+GESTURE_SECONDS);self.assertEqual(self.p.state,'idle')

    def test_a_new_live_state_interrupts_a_loose_gesture_but_not_a_held_one(self):
        self.p.enter('drag',0,'interaction',held=True);self.p.set_live('working','one',1);self.assertEqual(self.p.state,'drag')
        self.p.enter('drag',2,'live');self.p.set_live('thinking','two',3);self.assertEqual(self.p.state,'thinking')

    def test_a_settings_preview_of_a_gesture_is_left_to_the_studio(self):
        self.p.enter('drag',0,'preview');self.p.tick(9999);self.assertEqual(self.p.state,'drag')


class PetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([]);cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.path=pathlib.Path(self.temp.name)/'settings.json'
        save_atomic(self.path,dict(appearance=dict(audio_muted=True)))
        self.patch=patch.object(module,'SETTINGS',self.path);self.patch.start()
        self.pet=module.Pet(offline=True);self.pet.timer.stop();self.pet.slow_timer.stop();self.pet.hover_timer.stop()
        self.pet.show();self.pet.update_layout()
        self.now=[100.];d=self.pet.edge_dock;d.clock=lambda:self.now[0];d.idle=lambda:0.

    def tearDown(self):
        for w in (self.pet.cost_float,self.pet.confetti):w.hide()
        self.pet.cost_float.animation.stop();self.pet.confetti.timer.stop();self.pet.edge_dock.animation.stop()
        self.pet.voice.stop();self.pet.hide();self.patch.stop();self.temp.cleanup()

    def long_ago(self):self.pet.controller.started=time.monotonic()-600

    def tuck_right(self):
        p=self.pet;area=p.screen_area();p.drag_offset=QPoint(10,10);p.drag_origin=QPoint(0,0);p.dragged=True
        p.move(area.right()-p.width()//2,300);local=QPointF(10,10)
        p.mouseReleaseEvent(QMouseEvent(QEvent.Type.MouseButtonRelease,local,local+QPointF(p.pos()),Qt.MouseButton.LeftButton,Qt.MouseButton.NoButton,Qt.KeyboardModifier.NoModifier))
        d=p.edge_dock
        for _ in range(int(p.options['dock_tuck_seconds'])+2):
            self.now[0]+=1;d.update();d.animation.stop()
            if d.docked:p.move(d.target(d.tucked))
        p.controller.enter('idle',time.monotonic(),'live');p.tick();self.assertTrue(d.tucked)

    def other_asset(self,*avoid):
        return next(a for a in module.ASSETS if a not in avoid)

    def test_tucked_she_shows_the_peek_art_which_can_differ_from_hover(self):
        p=self.pet;self.tuck_right();hover=p.binding('hover')['asset']
        self.assertEqual(p.animation_id,hover)
        mine=self.other_asset(hover,p.binding('idle')['asset']);self.assertTrue(p.set_binding('peek',asset=mine))
        self.assertEqual(p.animation_id,mine);self.assertEqual(p.binding('hover')['asset'],hover)
        self.assertEqual(module.load_settings()['bindings']['peek'],dict(asset=mine))
        p.reset_binding('peek');self.assertEqual(p.animation_id,hover)

    def test_dragging_with_the_mouse_is_held_until_release(self):
        p=self.pet;local=QPointF(p.pet_rect.center()*p.scale_factor)
        p.mousePressEvent(QMouseEvent(QEvent.Type.MouseButtonPress,local,local+QPointF(p.pos()),Qt.MouseButton.LeftButton,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier))
        moved=local+QPointF(40,0)
        p.mouseMoveEvent(QMouseEvent(QEvent.Type.MouseMove,moved,moved+QPointF(p.pos()),Qt.MouseButton.NoButton,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier))
        self.assertEqual(p.state,'drag');self.assertTrue(p.controller.held)
        self.long_ago();p.tick();self.assertEqual(p.state,'drag')

    def test_a_drag_or_hover_started_without_the_mouse_does_not_get_stuck(self):
        p=self.pet
        for state in ('drag','hover'):
            p.react(state);self.assertEqual(p.state,state);self.assertFalse(p.controller.held)
            self.long_ago();p.tick();self.assertEqual(p.state,'idle',state)

    def test_a_live_drag_row_gives_way_to_the_next_task_state(self):
        p=self.pet;base=dict(message='',title='t',thread_id='a',stale=False,active=True,started=time.time(),events=[])
        p.on_status(dict(base,state='drag',turn_id='voice'));self.assertEqual(p.state,'drag')
        p.on_status(dict(base,state='thinking',turn_id='1'));self.assertEqual(p.state,'thinking')


if __name__=='__main__':unittest.main()
